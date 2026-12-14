"""csdebug/clang_tidy.py for real: the sPHENIX stack from CVMFS, a shared clone of ../coresoftware. Slow (minutes)."""

import json
import re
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
CORESOFTWARE = ROOT.parent / "coresoftware"
DST = "offline/packages/KFParticle_sPHENIX/KFParticle_DST.cc"


@pytest.fixture(scope="module")
def clone(tmp_path_factory) -> Path:
    repo = tmp_path_factory.mktemp("tidy-clone")
    subprocess.run(
        ["git", "clone", "-q", "-c", "core.autocrlf=false", "--shared", str(CORESOFTWARE), str(repo)],
        check=True,
        timeout=300,
    )
    return repo


def tidy_json(repo: Path, *files: str) -> dict:
    p = subprocess.run(
        [sys.executable, "-m", "csdebug.clang_tidy", "--json", *files],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_deletion_breaks_compile(clone):
    path = clone / DST
    original = path.read_bytes()
    try:
        # a deletion-only change: no added line, yet unchanged lines no longer compile
        path.write_bytes(b"".join(row for row in original.splitlines(True) if not row.startswith(b"#include")))
        errors = [d for d in tidy_json(clone, DST)["diagnostics"] if d["level"] == "error"]
        assert any(d["path"] == DST for d in errors)
    finally:
        path.write_bytes(original)


def sweep(repo: Path, *args: str) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-m", "csdebug", "sweep", *args]
    return subprocess.run(cmd, cwd=repo, capture_output=True, text=True, timeout=1200)


# a file with a known analyzer hit (a null track through a dynamic_cast, line 201), so the sweep must find something
CANDSEL = "offline/packages/KFParticle_sPHENIX/KFParticle_candidateSelection.cc"


def test_sweep_accept_then_quiet(clone):
    baseline = str(clone / "b.json")
    first = sweep(clone, "--baseline", baseline, CANDSEL)
    assert first.returncode == 0, first.stderr
    assert re.match(
        r"^sweep: [1-9]\d* new, 0 fixed, 0 accepted, 0 files failed to compile, took \d+s$",
        first.stderr.splitlines()[-1],
    ), first.stderr
    assert "note: Assuming 'v5_track' is null" in first.stdout  # the path notes come through
    assert not (clone / "b.last.json").exists()  # a run on named files never writes the last-run file
    accepted = sweep(clone, "--accept", "--baseline", baseline, CANDSEL)
    assert accepted.returncode == 0, accepted.stderr
    again = sweep(clone, "--baseline", baseline, CANDSEL)
    assert again.returncode == 0, again.stderr
    assert re.match(r"^sweep: 0 new, 0 fixed, [1-9]\d* accepted, 0 files", again.stderr.splitlines()[-1]), again.stderr
