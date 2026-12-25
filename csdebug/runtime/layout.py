"""What a package of the checkout installs, read from its Makefile.am and configure.ac: its headers (as included,
"<dir>/<name>.h") and its libraries. And the mixed-build check: which headers a checked package reaches in other
packages differ between the checkout and the release, so their findings can be marked suspect."""

import re
from collections.abc import Callable
from pathlib import Path

from csdebug import makefile_am

ASSIGN = re.compile(r"^\s*(?P<name>\w+)\s*\+?=(?P<value>.*)$", re.M)
PKGINCLUDEDIR = re.compile(r"^\$[({]includedir[)}]/(?P<dir>[\w.+-]+)$")
AC_INIT = re.compile(r"AC_INIT\(\s*\[?(?P<name>[\w.+-]+)\]?")
INCLUDE = re.compile(r'^\s*#\s*include\s*(?P<open>[<"])(?P<name>[^>"]+)[>"]', re.M)
SOURCES = ("*.h", "*.hpp", "*.hh", "*.cc", "*.cpp", "*.cxx", "*.C")
HEADERS = ("*.h", "*.hpp", "*.hh")
# A real class definition (not a forward declaration): has a base list or a body.
CLASS_DEF = re.compile(
    r"^\s*class\s+(?P<name>\w+)\b(?:\s+final)?\s*(?::(?P<bases>[^{;]+))?\{",
    re.M,
)


Reader = Callable[[Path], bytes]  # so a caller that reads many packages can read each file once


def _read(path: Path) -> bytes:
    return path.read_bytes()


def _text(path: Path, read: Reader) -> str:
    return read(path).decode("utf-8", errors="replace").replace("\r\n", "\n")


def _makefile(checkout: Path, package: str, read: Reader = _read) -> str:
    path = checkout / package / "Makefile.am"
    if not path.is_file():
        return ""
    return makefile_am.clean(_text(path, read))


def _values(text: str, name: str) -> list[str]:
    return [token for m in ASSIGN.finditer(text) if m["name"] == name for token in m["value"].split()]


def include_dir(checkout: Path, package: str, read: Reader = _read) -> str:
    """The folder its pkginclude_HEADERS go to: pkgincludedir, else AC_INIT's name, else the package's own name."""
    for value in _values(_makefile(checkout, package, read), "pkgincludedir"):
        if m := PKGINCLUDEDIR.match(value):
            return m["dir"]
    configure = checkout / package / "configure.ac"
    if configure.is_file() and (m := AC_INIT.search(_text(configure, read))):
        return m["name"]
    return Path(package).name


def installed_headers(checkout: Path, package: str, read: Reader = _read) -> dict[str, Path]:
    """Each header the package installs, as it is included ("<dir>/<name>.h", or "<name>.h" for include_HEADERS),
    mapped to its file in the checkout. A package that finds its headers (makefile_am.finds) installs every .h of its
    folder but the LinkDefs."""
    text = _makefile(checkout, package, read)
    folder = checkout / package
    names = _values(text, "pkginclude_HEADERS")
    if any("$" in name for name in names) and makefile_am.finds(text, ".h"):
        names = sorted(h.name for h in folder.glob("*.h") if not h.name.endswith("LinkDef.h"))
    found = {f"{include_dir(checkout, package, read)}/{Path(h).name}": folder / h for h in names}
    found.update({Path(h).name: folder / h for h in _values(text, "include_HEADERS")})
    return found


def libraries(checkout: Path, package: str) -> list[str]:
    """Its lib_LTLIBRARIES without .la (libtrackreco), each once, the names its .so files start with."""
    return list(
        dict.fromkeys(lib.removesuffix(".la") for lib in _values(_makefile(checkout, package), "lib_LTLIBRARIES"))
    )


def header_owners(checkout: Path, packages: list[str]) -> dict[str, str]:
    """Every installed header ("<dir>/<name>.h") mapped to the package that installs it."""
    return {name: package for package in packages for name in installed_headers(checkout, package)}


def _sources(folder: Path) -> list[Path]:
    return sorted(
        f
        for pattern in SOURCES
        for f in folder.rglob(pattern)
        if not any(p.startswith(".") for p in f.relative_to(folder).parts)
    )


def _reached(files: list[Path], owned: dict[str, Path], read: Reader) -> dict[str, Path]:
    """The headers in owned that these files include, directly or through each other."""
    # (file, its installed folder when it is a header from owned: a quoted "B.h" in it means that folder's B.h)
    todo: list[tuple[Path, str | None]] = [(f, None) for f in files]
    found: dict[str, Path] = {}
    while todo:
        path, folder = todo.pop()
        if not path.is_file():
            continue
        for m in INCLUDE.finditer(_text(path, read)):
            name = m["name"]
            if m["open"] == '"' and folder is not None and "/" not in name and f"{folder}/{name}" in owned:
                name = f"{folder}/{name}"  # the sibling first; without one, the include root (the bare name)
            if name in found or name not in owned or not owned[name].is_file():
                continue
            found[name] = owned[name]
            todo.append((owned[name], name.rpartition("/")[0] or None))
    return found


def reached_headers(
    checkout: Path,
    package: str,
    owned: dict[str, Path],
    read: Reader = _read,
    sources: list[Path] | None = None,
) -> dict[str, Path]:
    """The headers in owned that the package's sources reach. sources: those files, when the caller knows them (a
    nested package's aren't its parent's)."""
    return _reached(_sources(checkout / package) if sources is None else sources, owned, read)


def differing_headers(checkout: Path, checked: list[str], packages: list[str], release_include: Path) -> list[str]:
    """Headers of unchecked packages, reached from the checked packages' sources (following includes through those
    headers), whose checkout copy differs from the release's or is missing there. A checked package's own headers
    are installed with it, so they are never compared."""
    owned = {}
    for package in packages:
        if package not in checked:
            owned.update(installed_headers(checkout, package))
    reached = _reached([f for package in checked for f in _sources(checkout / package)], owned, _read)
    return sorted(
        name
        for name, mine in reached.items()
        if not (theirs := release_include / name).is_file() or theirs.read_bytes() != mine.read_bytes()
    )


def _base_names(text: str | None) -> list[str]:
    names: list[str] = []
    if not text:
        return names
    cleaned = text
    while "<" in cleaned:
        cleaned2 = re.sub(r"<[^<>]*>", "", cleaned)
        if cleaned2 == cleaned:
            break
        cleaned = cleaned2
    for part in cleaned.split(","):
        part = re.sub(r"\b(public|protected|private|virtual)\b", " ", part)
        tokens = re.findall(r"[A-Za-z_]\w*", part)
        if tokens:
            names.append(tokens[-1])
    return names


def module_classes(checkout: Path, packages: list[str]) -> dict[str, str]:
    """SubsysReco module class names defined in the checked packages, mapped to the package that defines them.

    The macro reports each module's C++ class (CSDEBUG_RAN). A module may inherit SubsysReco indirectly, so we
    follow base classes through the checked headers. Forward declarations are ignored; classes that do not reach
    SubsysReco are not modules (so library-only packages stay library-only).
    """
    owners: dict[str, str] = {}
    bases: dict[str, list[str]] = {}
    for package in packages:
        folder = checkout / package
        if not folder.is_dir():
            continue
        for path in sorted(
            f
            for pattern in HEADERS
            for f in folder.rglob(pattern)
            if not any(p.startswith(".") for p in f.relative_to(folder).parts)
        ):
            source = path.read_text(encoding="utf-8", errors="replace")
            for m in CLASS_DEF.finditer(source):
                before = source[: m.start()].rstrip()
                if re.search(r"\btemplate\s*<[^>]*>\s*$", before):
                    continue
                name = m["name"]
                if name in owners:
                    continue
                owners[name] = package
                bases[name] = _base_names(m.group("bases"))

    cache: dict[str, bool] = {"SubsysReco": True, "Fun4AllServer": False, "Fun4AllBase": False}

    def reaches(name: str, seen: set[str]) -> bool:
        if name in cache:
            return cache[name]
        if name in seen or name not in bases:
            return False
        seen.add(name)
        value = any(reaches(base, seen) for base in bases[name])
        cache[name] = value
        return value

    return {name: package for name, package in owners.items() if reaches(name, set())}
