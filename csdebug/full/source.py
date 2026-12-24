"""The source a full run builds from: a frozen copy of the checkout, uncommitted edits included; the sync of that copy
into the one that is compiled; and each package's fingerprints, which say by content what is out of date."""

import functools
import hashlib
import os
import shutil
import stat
import subprocess
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from csdebug.runtime import build, layout

TOOLS = Path(build.__file__).resolve().parent
TOOL_FILES = (build.ASSERT_HEADER, build.ASSERT_FILE)  # compiled into or linked with every package
AT_ONCE = 8  # files: on the shared disk nearly all the time goes to waiting for each small one
SUFFIXES = {pattern.removeprefix("*") for pattern in layout.SOURCES}


class SourceError(Exception):
    """git could not say what the checkout holds."""


class Prints(NamedTuple):
    own: str  # its own files only
    sources: str  # own files, reached headers of other packages, flags, tool files, release


def _each[T](work: Callable[[T], object], items: Iterable[T]) -> None:
    with ThreadPoolExecutor(AT_ONCE) as pool:
        list(pool.map(work, items))  # list: the first error is raised here


def _git(checkout: Path, *args: str) -> str:
    # status would otherwise take the index lock, in the way of whoever works in the checkout
    command = ["git", "--no-optional-locks", "-C", str(checkout), *args]
    try:
        done = subprocess.run(command, capture_output=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SourceError(f"git {args[0]} in {checkout}: {e}") from None
    if done.returncode != 0:
        raise SourceError(f"git {args[0]} failed in {checkout}: {os.fsdecode(done.stderr).strip()}")
    return os.fsdecode(done.stdout)


def listed(checkout: Path) -> list[str]:
    """What the checkout holds now: tracked and new files, not ignored ones."""
    names = _git(checkout, "ls-files", "-co", "--exclude-standard", "-z").split("\0")
    # an unmerged file is listed once per stage, a deleted one until the deletion is staged
    return [n for n in dict.fromkeys(filter(None, names)) if (checkout / n).is_symlink() or (checkout / n).is_file()]


def freeze(checkout: Path, dest: Path) -> dict:
    """Copy what the checkout holds now into dest, which must not exist."""
    names = listed(checkout)
    commit = _git(checkout, "rev-parse", "HEAD").strip()
    dirty = bool(_git(checkout, "status", "--porcelain"))
    dest.mkdir(parents=True)
    copied = set()

    def copy(name: str) -> None:
        path = checkout / name
        if path.is_symlink() or path.is_file():
            (dest / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dest / name, follow_symlinks=False)
            copied.add(name)

    _each(copy, names)
    return {"commit": commit, "dirty": dirty, "files": [name for name in names if name in copied]}


def _same(new: Path, old: Path) -> bool:
    if new.is_symlink() or old.is_symlink():
        return new.is_symlink() and old.is_symlink() and os.readlink(new) == os.readlink(old)
    if not old.is_file() or stat.S_IMODE(new.stat().st_mode) != stat.S_IMODE(old.stat().st_mode):
        return False
    return new.read_bytes() == old.read_bytes()


def _write_list(path: Path, files: Iterable[str]) -> None:
    part = path.with_name(path.name + ".part")
    part.write_bytes(b"".join(os.fsencode(name) + b"\0" for name in files))
    part.replace(path)


def _delete(source: Path, name: str) -> None:
    """Delete a file an earlier sync put there, and the folders that leaves empty."""
    path = source / name
    parents = [source / p for p in PurePosixPath(name).parents if p.parts]
    if any(p.is_symlink() for p in parents) or (path.is_dir() and not path.is_symlink()):
        return  # no longer ours: through a link lies another file, and a folder took the file's place
    path.unlink(missing_ok=True)
    for parent in parents:
        if not parent.is_dir() or any(parent.iterdir()):
            break
        parent.rmdir()


def sync(frozen: Path, files: list[str], source: Path) -> None:
    """Make source hold the frozen files, rewriting only those whose content or mode differ. Only files an earlier
    sync listed are deleted, never what autogen.sh made."""
    listing = source.with_name(source.name + ".files")
    earlier = [os.fsdecode(n) for n in listing.read_bytes().split(b"\0") if n] if listing.is_file() else []
    source.mkdir(parents=True, exist_ok=True)
    _write_list(listing, dict.fromkeys([*earlier, *files]))  # first, so an interrupted sync forgets nothing it wrote
    for name in set(earlier) - set(files):
        _delete(source, name)

    def update(name: str) -> None:
        new, old = frozen / name, source / name
        if _same(new, old):
            return
        old.parent.mkdir(parents=True, exist_ok=True)
        if old.is_symlink() or old.is_file():
            old.unlink()
        if new.is_symlink():
            old.symlink_to(os.readlink(new))
        else:
            shutil.copyfile(new, old)
            shutil.copymode(new, old)

    _each(update, files)
    _write_list(listing, files)


def find_packages(root: Path) -> list[str]:
    """Every folder with a Makefile.am and an autogen.sh, outside hidden folders."""
    found = []
    for folder, subfolders, files in os.walk(root):
        subfolders[:] = [s for s in subfolders if not s.startswith(".")]
        if "Makefile.am" in files and "autogen.sh" in files:
            found.append(Path(folder).relative_to(root).as_posix())
    return sorted(found)


def _digest(parts: Iterable[str]) -> str:
    total = hashlib.sha256()
    for part in parts:
        data = os.fsencode(part)
        total.update(len(data).to_bytes(8, "big") + data)  # each part's length, so parts can't run together
    return total.hexdigest()


def _flags() -> str:
    """The check flags, the same text wherever the tool is installed."""
    here = Path(build.__file__).resolve().parent  # where assert_flags points
    asserts = build.assert_flags().replace(str(here / build.ASSERT_HEADER), build.ASSERT_HEADER)
    return f"{build.CXXFLAGS}\n{build.LDFLAGS}\n{asserts}"


def package_files(files: Iterable[str], packages: list[str]) -> dict[str, list[str]]:
    """Each package's own files: a file belongs to the deepest package around it."""
    own: dict[str, list[str]] = {package: [] for package in packages}
    for name in sorted(files):
        for parent in PurePosixPath(name).parents:
            if str(parent) in own:
                own[str(parent)].append(name)
                break
    return own


def reached(
    root: Path,
    package: str,
    names: list[str],
    installed: dict[str, dict[str, Path]],
    read: layout.Reader = Path.read_bytes,
) -> dict[str, Path]:
    """The other packages' headers that the sources among its own files reach. installed: each package's headers."""
    sources = []
    for name in names:
        inside = PurePosixPath(name).relative_to(package)
        if inside.suffix in SUFFIXES and not any(p.startswith(".") for p in inside.parts):
            sources.append(root / name)
    owned = {name: path for other in installed if other != package for name, path in installed[other].items()}
    return layout.reached_headers(root, package, owned, read, sources)


def fingerprints(root: Path, files: list[str], packages: list[str], release: str) -> dict[str, Prints]:
    """Each package's fingerprints, by content."""
    # both live only for this call: the files may be edited before the next one
    read = functools.cache(lambda path: path.read_bytes())
    content = functools.cache(lambda path: hashlib.sha256(read(path)).hexdigest())

    own = package_files(files, packages)
    _each(content, [path for names in own.values() for name in names if not (path := root / name).is_symlink()])
    installed = {package: layout.installed_headers(root, package, read) for package in packages}
    tools = [content(TOOLS / name) for name in TOOL_FILES]

    prints = {}
    for package in packages:
        parts = []
        for name in own[package]:
            path = root / name
            link = path.is_symlink()
            parts += [name, "link" if link else "file", os.readlink(path) if link else content(path)]
        found = reached(root, package, own[package], installed, read)
        mine = _digest(parts)
        exempt = build.EXEMPT.get(package, build.Exempt())
        everything = [mine, release, _flags(), exempt.flags, str(exempt.no_code), *tools]
        everything += [part for name in sorted(found) for part in (name, content(found[name]))]
        prints[package] = Prints(mine, _digest(everything))
    return prints
