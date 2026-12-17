"""The runtime analyzer runs on the cluster only: the setup check that says what is missing elsewhere, and the chain
files (chains/<name>/chain.toml) that name a chain's macro and the packages it rebuilds."""

import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from csdebug import settings

CHAINS = settings.ROOT / "chains"
SETUP_HINT = "<stack>" + settings.SETUP_IN_STACK
OS_RELEASE = Path("/etc/os-release")
STACK_OS = re.compile(r"^(?:alma|rhel|rocky|centos|el)(?P<major>\d+)")  # alma9.2-gcc-14.2.0 -> 9
EL_IDS = {"almalinux", "rhel", "rocky", "centos"}


@dataclass(frozen=True)
class Chain:
    name: str
    folder: Path
    macro: Path
    packages: tuple[str, ...]  # checkout-relative, in build order
    source: str  # where the macro came from, so drift can be noticed


def read_os_release(path: Path = OS_RELEASE) -> dict[str, str]:
    """/etc/os-release as a dict (quotes removed); {} when it can't be read."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    pairs = (line.split("=", 1) for line in lines if "=" in line and not line.lstrip().startswith("#"))
    return {name.strip(): value.strip().strip('"').strip("'") for name, value in pairs}


def host_problem(config: Mapping[str, str], os_release: Mapping[str, str]) -> str | None:
    """The stack is built for one OS (its folder says which: alma9.2-... is EL9); its compiler links against that
    OS's system files, so another host (Ubuntu, WSL, EL8) can't build with it."""
    stack_name = Path((config.get("STACK") or settings.DEFAULT_STACK).rstrip("/")).name
    m = STACK_OS.match(stack_name)
    if not m:
        return None
    major = m["major"]
    el = os_release.get("ID", "") in EL_IDS or "rhel" in os_release.get("ID_LIKE", "").split()
    if el and os_release.get("VERSION_ID", "").split(".")[0] == major:
        return None
    host = os_release.get("PRETTY_NAME") or os_release.get("ID") or "unknown"
    return f"this host is {host}; the stack {stack_name} builds only on an EL{major} host (an sPHENIX node)"


def setup_problems(
    system: str,
    config: Mapping[str, str],
    env: Mapping[str, str],
    exists=os.path.exists,
    os_release=None,
    clone: Path | None = None,
) -> list[str]:
    """One line per thing missing for a cluster run, each saying what to do; [] when the setup is right.
    os_release: /etc/os-release's fields (read when None); clone: this clone's folder (settings.ROOT when None)."""
    problems = []
    clone = settings.ROOT if clone is None else clone
    if any(c.isspace() for c in str(clone)):
        problems.append(
            f"this clone's path holds whitespace ({clone}): the compiler flags and autotools split paths at spaces, "
            "so clone it somewhere else"
        )
    if system != "Linux":
        problems.append(f"the runtime analyzer runs only on an sPHENIX Linux node (this is {system})")
    elif config.get("STACK") != "none":
        host = host_problem(config, read_os_release() if os_release is None else os_release)
        if host:
            problems.append(host)
    script = settings.setup_script(dict(config))
    release = settings.release(dict(config))
    if script is None:
        problems.append('STACK = "none" in config.local.toml: the runtime analyzer needs the sPHENIX stack')
    elif not exists(script):
        problems.append(f"no sPHENIX stack: {script} not found (is CVMFS mounted? STACK in config.local.toml)")
    offline = env.get("OFFLINE_MAIN", "")
    if not offline:
        problems.append(f"the stack is not set up in this shell: source {script or SETUP_HINT} -n {release}")
        return problems
    stack_root = (config.get("STACK") or settings.DEFAULT_STACK).rstrip("/")
    if script is not None and not offline.startswith(stack_root + "/"):
        problems.append(f"$OFFLINE_MAIN ({offline}) is not under the stack ({stack_root})")
    if f"/{release}/" not in offline.rstrip("/") + "/":
        found = Path(offline.rstrip("/")).name
        problems.append(
            f"this shell is set up for {found}, not {release}: source {script or SETUP_HINT} -n {release} "
            "(or set SPHENIX_RELEASE in config.local.toml)"
        )
    return problems


def load_chain(name: str, checkout: Path, root: Path = CHAINS) -> Chain:
    """chains/<name>/chain.toml, checked against the checkout; ValueError naming the problem."""
    path = root / name / "chain.toml"
    if not path.is_file():
        known = sorted(p.parent.name for p in root.glob("*/chain.toml"))
        raise ValueError(f"no chain {name!r}: {path} not found (chains: {', '.join(known) or 'none'})")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"{path}: {e}") from None
    for key in ("macro", "source", "packages"):
        if key not in data:
            raise ValueError(f"{path}: no {key}")
    packages = [str(p) for p in data["packages"]]
    seen = set()
    for package in packages:
        if package in seen:
            raise ValueError(f"{path}: {package} is listed twice")
        seen.add(package)
        if not (checkout / package / "Makefile.am").is_file():
            raise ValueError(f"{path}: {package} has no Makefile.am in {checkout}")
    macro = root / name / str(data["macro"])
    if not macro.is_file():
        raise ValueError(f"{path}: macro {macro.name} not found in {macro.parent}")
    return Chain(name, root / name, macro, tuple(packages), str(data["source"]))
