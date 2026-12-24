"""The build job of a full run: one cache of all packages, built into one install, then hard-linked into the run's
snapshot, which is all the macro jobs see.

A file in the install is never written into, only replaced or deleted: a snapshot shares its inode. A package is
"unfinished" in state.json from before its files change until they are whole again, so a killed build is rebuilt.
"""

import contextlib
import graphlib
import json
import os
import secrets
import shutil
import socket
import stat
import sys
import threading
import time
from collections.abc import Callable, Collection, Iterator
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass
from pathlib import Path

from csdebug import makefile_am, stack
from csdebug.full import source
from csdebug.full.source import Prints
from csdebug.runtime import build, layout

AT_ONCE = 2  # packages
JOBS = 2  # make -j of each
SKIPPED = {
    "offline/QA/Calorimeters/caloTreeGen": "installs the same library as offline/packages/caloTreeGen, "
    "which is the one the release builds",
}


@dataclass(frozen=True)
class Entry:  # state.json: {"release": str, "packages": {name: Entry}}
    state: str  # "built", "failed" or "unfinished"
    prints: Prints
    links: dict[str, bool]  # each package it links -> True: ours, False: the release's
    files: list[str]  # what it installed, relative to the install
    problem: str
    seconds: float


def buildable(root: Path, packages: list[str]) -> list[str]:
    """The packages without the skipped ones. No two may install the same library: the last one built would win."""
    kept = [package for package in packages if package not in SKIPPED]
    owners: dict[str, str] = {}
    for package in kept:
        for lib in layout.libraries(root, package):
            if (other := owners.setdefault(lib, package)) != package:
                raise ValueError(f"{other} and {package} both install {lib}: add the unused one to cache.SKIPPED")
    return kept


def needs(root: Path, packages: list[str]) -> dict[str, set[str]]:
    """The packages whose libraries each one's Makefile.am links."""
    owners = {lib: package for package in packages for lib in layout.libraries(root, package)}
    graph = {}
    for package in packages:
        text = (root / package / "Makefile.am").read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
        libs = ["lib" + token[2:] for token in makefile_am.clean(text).split() if token.startswith("-l")]
        graph[package] = {owners[lib] for lib in libs if lib in owners} - {package}
    return graph


def in_order(graph: dict[str, set[str]]) -> list[str]:
    """Each package after those it links."""
    try:
        return list(graphlib.TopologicalSorter({p: sorted(graph[p]) for p in sorted(graph)}).static_order())
    except graphlib.CycleError as e:
        raise ValueError("packages link each other in a loop: " + " -> ".join(e.args[1])) from None


def saved_state(folder: Path) -> dict:
    """state.json as it is, {} without one. No lock: it is replaced in one step."""
    path = folder / "state.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def read_state(folder: Path, release: str) -> dict[str, Entry] | None:
    """What is built for this release; None when nothing of it can be used."""
    saved = saved_state(folder)
    if saved.get("release") != release or not (folder / "install").is_dir():
        return None
    return {name: Entry(**one | {"prints": Prints(*one["prints"])}) for name, one in saved["packages"].items()}


def out_of_date(
    package: str,
    state: dict[str, Entry],
    prints: dict[str, Prints],
    links: dict[str, bool],
    retry: Collection[str] = (),
) -> bool:
    """retry: packages to build again if they failed, though nothing changed."""
    entry = state.get(package)
    return (
        entry is None
        or entry.state == "unfinished"
        or (entry.state == "failed" and package in retry)
        or entry.prints.sources != prints[package].sources
        or entry.links != links
    )


def _built(state: dict[str, Entry], package: str) -> bool:
    return package in state and state[package].state == "built"


def planned(
    order: list[str],
    graph: dict[str, set[str]],
    state: dict[str, Entry],
    prints: dict[str, Prints],
    retry: Collection[str] = (),
) -> list[str]:
    """What will be built, taking each planned package to build."""
    todo: dict[str, None] = {}
    for package in order:
        links = {other: other in todo or _built(state, other) for other in graph[package]}
        if out_of_date(package, state, prints, links, retry):
            todo[package] = None
    return list(todo)


def _raise(error: OSError) -> None:
    raise error


def _listing(folder: Path) -> list[str]:
    """Every file and symlink under the folder."""
    found = []
    for top, folders, files in os.walk(folder, onerror=_raise):
        links = [name for name in folders if os.path.islink(os.path.join(top, name))]
        found += [(Path(top) / name).relative_to(folder).as_posix() for name in [*files, *links]]
    return sorted(found)


def _unchanged(new: Path, old: Path) -> bool:
    if new.is_symlink() or old.is_symlink() or not old.is_file():
        return False
    one, two = new.stat(), old.stat()
    if (one.st_size, stat.S_IMODE(one.st_mode)) != (two.st_size, stat.S_IMODE(two.st_mode)):
        return False  # without reading libraries of hundreds of MB
    return new.read_bytes() == old.read_bytes()


def place(staged: Path, install: Path) -> list[str]:
    """Move the staged files into the install, each in one step; returns them all. An identical file stays."""
    names = _listing(staged)
    for name in names:
        new, old = staged / name, install / name
        if not _unchanged(new, old):
            old.parent.mkdir(parents=True, exist_ok=True)
            new.replace(old)
    return names


def remove(install: Path, files: list[str]) -> None:
    """Delete these files and the folders that leaves empty, never the install itself."""
    for name in files:
        path = install / name
        path.unlink(missing_ok=True)
        for parent in path.parents:
            if parent == install or not parent.is_dir() or any(parent.iterdir()):
                break
            parent.rmdir()


def snapshot(install: Path, dest: Path) -> None:
    """Hard links to the install's files in dest, which must not exist."""
    if dest.exists():
        raise FileExistsError(f"the snapshot {dest} exists already")
    part = dest.with_name(dest.name + ".part")
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir(parents=True)
    for name in _listing(install):
        old, new = install / name, part / name
        new.parent.mkdir(parents=True, exist_ok=True)
        if old.is_symlink():
            new.symlink_to(os.readlink(old))
        else:
            os.link(old, new)
    part.rename(dest)


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None


def _look(path: Path) -> tuple[str, int] | None:
    """The lock's content and mtime: what a live holder changes."""
    try:
        return path.read_text(encoding="utf-8", errors="replace"), path.stat().st_mtime_ns
    except FileNotFoundError:
        return None


def _condor_id() -> str:
    ad = os.environ.get("_CONDOR_JOB_AD")
    text = (_read(Path(ad)) if ad else None) or ""
    fields = dict(line.split(" = ", 1) for line in text.splitlines() if " = " in line)
    return f"{fields['ClusterId']}.{fields.get('ProcId', '0')}" if "ClusterId" in fields else "-"


def _marker(path: Path, content: str) -> Path:
    return path.with_name(f"{path.name}.{(content.split() or [''])[-1]}.taken")


def _take_over(path: Path, seen: tuple[str, int], mine: Path) -> bool:
    """Replace the dead holder's lock, seen so, with mine. Of those who saw it, the one who creates the marker goes on."""
    marker = _marker(path, seen[0])
    try:
        os.close(os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        return False
    try:
        if _look(path) != seen:  # someone took it over before we made the marker, or the holder lives
            return False
        mine.replace(path)
        return True
    finally:
        marker.unlink(missing_ok=True)


def _acquire(path: Path, mine: Path, content: str, beat: float, dead: float, limit: float) -> None:
    """link() puts the lock there with its content, or not at all. A holder is dead once content and mtime have stood
    still for `dead` seconds of our own clock: machines' clocks may differ."""
    start = since = time.monotonic()
    seen, told = None, False
    while True:
        try:
            os.link(mine, path)
            return
        except FileExistsError:
            if _read(path) == content:  # a shared file system can report this for a link it made
                return
        look = _look(path)
        now = time.monotonic()
        if look is None:
            continue
        holder = look[0].strip()
        if look != seen:
            seen, since = look, now
        elif now - since >= dead and _take_over(path, look, mine):
            return
        if now - start > limit:
            raise RuntimeError(
                f"gave up on the lock {path}, held by {holder} (if that is gone, delete it and {_marker(path, holder)})"
            )
        if not told:
            print(f"waiting for the lock {path}, held by {holder}", flush=True)
            told = True
        time.sleep(min(beat / 2, dead / 4, 10))


@contextlib.contextmanager
def shared_lock(
    path: Path, beat: float = 60, dead: float = 900, wait: float = 6 * 3600
) -> Iterator[Callable[[], None]]:
    """One holder among all machines. Yields check(), which raises once the lock is no longer ours."""
    token = secrets.token_hex(8)
    content = f"{socket.gethostname()} {os.getpid()} {_condor_id()} {token}\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    mine = path.with_name(f"{path.name}.{token}.new")
    mine.write_text(content, encoding="utf-8")
    try:
        _acquire(path, mine, content, beat, dead, wait)
    finally:
        mine.unlink(missing_ok=True)

    def check() -> None:
        if _read(path) != content:
            raise RuntimeError(f"the lock {path} is no longer ours: another build took it over")

    done = threading.Event()

    def touch() -> None:
        while not done.wait(beat):
            with contextlib.suppress(OSError):  # a passing error of the shared disk: the next beat tries again
                if _read(path) == content:
                    os.utime(path)

    heart = threading.Thread(target=touch, daemon=True)
    heart.start()
    try:
        yield check
    finally:
        done.set()
        heart.join()
        if _read(path) == content:
            path.unlink(missing_ok=True)


def _write_json(path: Path, data: dict) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    part.replace(path)


class _Cache:
    """F/cache under the lock. Only the main thread changes the install or the state; the workers only fill stages."""

    def __init__(self, folder: Path, release: str, check: Callable[[], None]):
        self.folder, self.release, self.check = folder, release, check
        self.install = folder / "install"
        self.path = folder / "state.json"
        saved = read_state(folder, release)
        self.state: dict[str, Entry] = saved or {}
        if saved is None:
            check()
            if self.install.exists():
                shutil.rmtree(self.install)
            self.install.mkdir(parents=True)
            self.save()

    def save(self) -> None:
        self.check()
        packages = {name: asdict(entry) for name, entry in self.state.items()}
        _write_json(self.path, {"release": self.release, "packages": packages})

    def set(self, package: str, entry: Entry) -> None:
        self.state[package] = entry
        self.save()

    def remove(self, files: list[str]) -> None:
        self.check()
        remove(self.install, files)

    def unfinished(self, package: str, prints: Prints, files: list[str]) -> None:
        old = self.state.get(package)
        files = sorted({*(old.files if old else []), *files})
        self.set(package, Entry("unfinished", prints, {}, files, "", old.seconds if old else 0))

    def prepare(self, root: Path, todo: list[str], packages: list[str], prints: dict[str, Prints]) -> None:
        """Before anything compiles: drop packages that are gone, and give every planned one its new headers, as
        packages include each other's whatever the order."""
        for package in sorted(set(self.state) - set(packages)):
            self.remove(self.state[package].files)
            del self.state[package]
            self.save()
        headers = {}
        for package in todo:
            found = layout.installed_headers(root, package)
            headers[package] = {f"include/{name}": path for name, path in found.items() if path.is_file()}
            self.unfinished(package, prints[package], list(headers[package]))
        for package in todo:  # all removed before any is copied: a header may have moved to another package
            self.remove(self.state[package].files)
        for package in todo:
            for name, path in headers[package].items():
                self.check()
                new = self.install / name
                new.parent.mkdir(parents=True, exist_ok=True)
                new.unlink(missing_ok=True)
                shutil.copyfile(path, new)
                shutil.copymode(path, new)

    def keep(self, package: str, stage: Path, prints: Prints, links: dict[str, bool], seconds: float) -> None:
        """Move a package that built from its stage into the install."""
        old = self.state[package].files
        staged = build.staged(stage, self.install)
        files = _listing(staged)
        # listed before they arrive: if we are killed now, the next build still knows them
        self.unfinished(package, prints, files)
        self.check()
        place(staged, self.install)
        self.remove(sorted(set(old) - set(files)))
        self.set(package, Entry("built", prints, links, files, "", seconds))


def _build(
    cache: _Cache,
    checkout: Path,
    env: dict[str, str],
    graph: dict[str, set[str]],
    order: list[str],
    todo: list[str],
    prints: dict[str, Prints],
    retry: list[str],
) -> None:
    """Build what is out of date, each package once all it links are finished, the longest remaining chain first."""
    chain: dict[str, float] = {}
    for package in reversed(order):
        entry = cache.state.get(package)
        users = [chain[user] for user in chain if package in graph[user]]
        chain[package] = ((entry.seconds if entry else 0) or 1) + max(users, default=0)
    waiting, finished = set(order), set()
    running: dict = {}
    total, count, error = len(todo), 0, ""

    def work(package: str, stage: Path) -> tuple[str | None, float]:
        started = time.monotonic()
        problem = None
        try:
            build.build_package(checkout, package, cache.folder, env, jobs=JOBS, stage=stage)
        except build.BuildError as e:
            problem = str(e)
        return problem, round(time.monotonic() - started, 3)

    with ThreadPoolExecutor(AT_ONCE) as pool:
        while True:
            while not error and len(running) < AT_ONCE:
                ready = sorted(p for p in waiting if graph[p] <= finished)
                if not ready:
                    break
                package = max(ready, key=chain.__getitem__)
                waiting.remove(package)
                links = {other: _built(cache.state, other) for other in graph[package]}
                if not out_of_date(package, cache.state, prints, links, retry):
                    finished.add(package)
                    continue
                if package not in todo:  # something it links failed: its files stay until it is placed
                    total += 1
                    cache.unfinished(package, prints[package], [])
                stage = cache.folder / "stage" / package.replace("/", "_")
                shutil.rmtree(stage, ignore_errors=True)
                running[pool.submit(work, package, stage)] = package, stage, links
            if not running:
                break
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in done:
                package, stage, links = running.pop(future)
                try:
                    problem, seconds = future.result()
                except Exception as e:  # not the package's fault: it stays unfinished, and nothing more starts
                    error = f"{package}: {type(e).__name__}: {e}"
                    continue
                if problem is None:
                    cache.keep(package, stage, prints[package], links, seconds)
                else:  # none of its files may stay: its users get the release's headers and library
                    cache.remove(cache.state[package].files)
                    cache.set(package, Entry("failed", prints[package], links, [], problem, seconds))
                shutil.rmtree(stage, ignore_errors=True)
                finished.add(package)
                count += 1
                print(f"{package}: {cache.state[package].state}, {seconds:.0f} s, {count} of {total}", flush=True)
    if error:
        raise RuntimeError(error)


def _mixed(
    root: Path, own: dict[str, list[str]], packages: list[str], state: dict[str, Entry], release_include: Path
) -> dict[str, list[str]]:
    """For each built package, the headers of failed packages it reaches that are not the release's: it was compiled
    with ours, and runs with the release's library."""
    installed = {package: layout.installed_headers(root, package) for package in packages}
    failed = {name for p in packages if not _built(state, p) for name in installed[p]}
    mixed = {}
    for package in packages:
        if not _built(state, package):
            continue
        reached = source.reached(root, package, own[package], installed)
        differing = sorted(
            name
            for name, mine in reached.items()
            if name in failed
            and (not (theirs := release_include / name).is_file() or theirs.read_bytes() != mine.read_bytes())
        )
        if differing:
            mixed[package] = differing
    return mixed


def _build_all(rundir: Path, check: Callable[[], None]) -> None:
    full = rundir.parent.parent
    folder = full / "cache"
    run = json.loads((rundir / "run.json").read_text(encoding="utf-8"))
    checkout = folder / "source"
    files = _listing(rundir / "source")
    check()
    source.sync(rundir / "source", files, checkout)
    found = source.find_packages(checkout)
    packages = buildable(checkout, found)
    graph = needs(checkout, packages)
    order = in_order(graph)
    prints = source.fingerprints(checkout, files, found, run["release"])
    env = stack.stack_env(run["release"])
    cache = _Cache(folder, run["release"], check)
    retry = run["retry"]
    todo = planned(order, graph, cache.state, prints, retry)
    check()
    shutil.rmtree(folder / "stage", ignore_errors=True)
    (folder / "stage").mkdir(parents=True)
    build.build_assert_handler(folder, env)  # before the packages: they all link it
    cache.prepare(checkout, todo, packages, prints)
    _build(cache, checkout, env, graph, order, todo, prints, retry)
    check()
    build.build_canary(folder, env)
    build.build_watcher(folder, env)

    dest = full / "snapshots" / rundir.name
    check()
    if not (dest / "build.json").exists():  # an earlier try of this run stopped half way
        shutil.rmtree(dest, ignore_errors=True)
    snapshot(cache.install, dest / "install")
    told = {
        p: {"state": e.state, "problem": e.problem, "own": e.prints.own, "sources": e.prints.sources}
        for p, e in sorted(cache.state.items())
    }
    for p in sorted(set(found) - set(packages)):
        told[p] = {"state": "failed", "problem": SKIPPED[p], "own": prints[p].own, "sources": prints[p].sources}
    own = source.package_files(files, found)
    mixed = _mixed(checkout, own, packages, cache.state, Path(env["OFFLINE_MAIN"]) / "include")
    built = {"release": run["release"], "commit": run["commit"], "dirty": run["dirty"]}
    _write_json(dest / "build.json", built | {"packages": told, "mixed": mixed})


def build_all(rundir: Path) -> int:
    """0 when the run's snapshot and build.json were written, whatever packages failed."""
    rundir = rundir.resolve()
    try:
        with shared_lock(rundir.parent.parent / "cache" / "lock") as check:
            _build_all(rundir, check)
    except Exception as e:  # one line for the job's log, whatever it was
        print(f"full build: {type(e).__name__}: {' '.join(str(e).split())}", file=sys.stderr)
        return 1
    return 0
