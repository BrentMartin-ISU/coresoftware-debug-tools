"""csdebug/runtime/setup.py: the cluster-only setup check and the chain files (chains/<name>/chain.toml)."""

from pathlib import Path

import pytest

from csdebug.runtime import setup

STACK = "/cvmfs/sphenix.sdcc.bnl.gov/alma9.2-gcc-14.2.0"
EL9 = {"ID": "almalinux", "ID_LIKE": "rhel centos fedora", "VERSION_ID": "9.2", "PRETTY_NAME": "AlmaLinux 9.2"}
UBUNTU = {"ID": "ubuntu", "ID_LIKE": "debian", "VERSION_ID": "24.04", "PRETTY_NAME": "Ubuntu 24.04 LTS"}
KFP = [
    "offline/packages/tpctrackreco",
    "offline/packages/trackreco",
    "offline/packages/tpc",
    "offline/packages/PHGarfield",
    "calibrations/tracking/NNScaleMap",
    "offline/packages/globalvertex",
    "offline/packages/CaloReco",
    "offline/packages/KFParticle_sPHENIX",
]


def test_off_cluster_problems():
    text = "\n".join(setup.setup_problems("Darwin", {}, exists=lambda path: False, os_release=UBUNTU))
    assert "Darwin" in text and "no sPHENIX stack" in text


def test_clone_path_with_whitespace_is_named():
    spaced = Path("/home/x y/coresoftware-debug-tools")
    problems = setup.setup_problems("Linux", {}, exists=lambda p: True, os_release=EL9, clone=spaced)
    assert len(problems) == 1 and "/home/x y/coresoftware-debug-tools" in problems[0] and "clone" in problems[0]
    plain = Path("/home/x/coresoftware-debug-tools")
    assert setup.setup_problems("Linux", {}, exists=lambda p: True, os_release=EL9, clone=plain) == []


def test_stack_none_refused():
    problems = setup.setup_problems("Linux", {"STACK": "none"}, exists=lambda p: True, os_release=EL9)
    assert any('STACK = "none"' in line for line in problems)


def test_the_shells_own_release_does_not_matter(monkeypatch):
    # stack_env sources the release itself, so a shell set up for new.12, or for nothing, is fine
    for offline in (STACK + "/release/release_new/new.12", ""):
        monkeypatch.setenv("OFFLINE_MAIN", offline)
        assert setup.setup_problems("Linux", {}, exists=lambda p: True, os_release=EL9) == []


def test_all_present_is_empty():
    assert setup.setup_problems("Linux", {}, exists=lambda p: True, os_release=EL9) == []


def test_host_must_match_the_stack():
    problems = setup.setup_problems("Linux", {}, exists=lambda p: True, os_release=UBUNTU)
    assert len(problems) == 1 and "Ubuntu 24.04" in problems[0] and "EL9" in problems[0]
    assert setup.host_problem({}, {"ID": "rocky", "VERSION_ID": "9.4", "PRETTY_NAME": "Rocky 9.4"}) is None
    problem = setup.host_problem({}, {"ID": "almalinux", "VERSION_ID": "8.10", "PRETTY_NAME": "Alma 8.10"})
    assert problem is not None and "8.10" in problem


def test_os_release_parsed(tmp_path):
    f = tmp_path / "os-release"
    f.write_text('ID="almalinux"\nVERSION_ID="9.2"\n# comment\nPRETTY_NAME="AlmaLinux 9.2 (Turquoise Kodkod)"\n')
    assert setup.read_os_release(f) == {
        "ID": "almalinux",
        "VERSION_ID": "9.2",
        "PRETTY_NAME": "AlmaLinux 9.2 (Turquoise Kodkod)",
    }


def _checkout(tmp_path: Path, packages: list[str]) -> Path:
    checkout = tmp_path / "coresoftware"
    for package in packages:
        (checkout / package).mkdir(parents=True)
        (checkout / package / "Makefile.am").write_text("")
    return checkout


def test_load_kfp_chain(tmp_path):
    chain = setup.load_chain("kfp", _checkout(tmp_path, KFP))
    assert list(chain.packages) == KFP
    assert chain.macro.name == "Fun4All_HF.C" and chain.macro.is_file()
    assert chain.source


def _chain(tmp_path: Path, packages: list[str]) -> Path:
    root = tmp_path / "chains"
    (root / "x").mkdir(parents=True)
    (root / "x" / "M.C").write_text("")
    listed = ", ".join(f'"{p}"' for p in packages)
    (root / "x" / "chain.toml").write_text(f'macro = "M.C"\nsource = "test"\npackages = [{listed}]\n')
    return root


def test_chain_duplicate_package(tmp_path):
    root = _chain(tmp_path, ["offline/packages/a", "offline/packages/a"])
    with pytest.raises(ValueError, match="offline/packages/a"):
        setup.load_chain("x", _checkout(tmp_path, ["offline/packages/a"]), root=root)


def test_chain_package_not_in_checkout(tmp_path):
    root = _chain(tmp_path, ["offline/packages/gone"])
    with pytest.raises(ValueError, match="offline/packages/gone"):
        setup.load_chain("x", _checkout(tmp_path, []), root=root)


def test_chain_package_outside_the_checkout(tmp_path):
    other = tmp_path / "other"  # a real package, but beside the checkout
    other.mkdir()
    (other / "Makefile.am").write_text("")
    checkout = _checkout(tmp_path / "co", ["offline/packages/a"])
    for package in ("../../other", str(other), "."):
        root = _chain(tmp_path / str(len(package)), [package])
        with pytest.raises(ValueError, match=r"chain\.toml: .* is not inside the checkout"):
            setup.load_chain("x", checkout, root=root)


def test_chain_package_written_two_ways_is_a_duplicate(tmp_path):
    root = _chain(tmp_path, ["offline/packages/a", "./offline/packages/a/"])
    with pytest.raises(ValueError, match="offline/packages/a is listed twice"):
        setup.load_chain("x", _checkout(tmp_path, ["offline/packages/a"]), root=root)


def test_unknown_chain_names_the_folder(tmp_path):
    with pytest.raises(ValueError, match="nochain"):
        setup.load_chain("nochain", _checkout(tmp_path, []), root=tmp_path / "chains")
