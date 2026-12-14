"""csdebug/cases.py for real: the rebuilt bug cases through the stack's analyzer. Slow (about a minute)."""

import subprocess
import sys
from pathlib import Path

import pytest

from csdebug import settings

pytestmark = [
    pytest.mark.stack,
    pytest.mark.skipif(
        not Path(settings.setup_script(settings.load_config()) or "").is_file(),
        reason="CVMFS stack not mounted (or STACK = none)",
    ),
]

ROOT = Path(__file__).resolve().parent.parent


def test_every_case_as_expected():
    cmd = [sys.executable, "-m", "csdebug", "cases"]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=900)
    assert p.returncode == 0, p.stdout + p.stderr
    n = len(list((ROOT / "csdebug" / "cases").glob("*.cc")))
    assert p.stdout.splitlines()[-1] == f"cases: {n} ok, 0 failed"
