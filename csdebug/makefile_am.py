"""A coresoftware package's compile flags and built files, read from its Makefile.am (pure; used by sweep.py).

The sweep compiles every file with the CI job's generic flags (compile_commands.py). A package adds its own in
AM_CPPFLAGS and AM_CXXFLAGS: defines, include folders of external packages, -fopenmp, `geant4-config --cflags`.
cppflags() takes those it understands and reports the rest (per-target flags too), so a flag is never dropped
silently. is_built() says whether a .cc is named in the Makefile.am, or found by its $(wildcard *.cc); a file that is
not is analysed but listed apart (it may no longer compile, and it never ships).
"""

import re
from collections.abc import Mapping

ASSIGN = re.compile(r"^\s*(?P<name>\w*(?:CPP|CXX)FLAGS)\s*\+?=(?P<value>.*)$", re.M)
OWN = ("AM_CPPFLAGS", "AM_CXXFLAGS")  # the package's flags; per-target ones (libx_la_CXXFLAGS) are reported
VAR = re.compile(r"^\$(?:\((?P<a>\w+)\)|\{(?P<b>\w+)\})(?P<rest>.*)$")
ROOT_INCDIR = "`root-config --incdir`"
# its -D defines are unused in coresoftware, and its -W/-std flags are the CI job's business: only the headers count
GEANT4_CONFIG = ("`geant4-config --cflags`", "`geant4-config --cflags | sed 's/-I/-isystem/g'`")
OWN_AGAIN = ("$(AM_CPPFLAGS)", "${AM_CPPFLAGS}", "$(AM_CXXFLAGS)", "${AM_CXXFLAGS}")  # x_CPPFLAGS = $(AM_CPPFLAGS)
# include folders the generic flags already cover: the installed headers, the package folder, ROOT's headers
COVERED = ("$(includedir)", "${includedir}", "$(srcdir)", "${srcdir}", ROOT_INCDIR)


def _tokens(text: str) -> list[tuple[str, bool]]:
    """(word, whether it is the package's own flag), in file order."""
    joined = text.replace("\\\n", " ")
    tokens: list[tuple[str, bool]] = []
    for m in ASSIGN.finditer(joined):
        own = m["name"] in OWN
        value = m["value"]
        for command in (ROOT_INCDIR, *GEANT4_CONFIG):
            value = value.replace(command, command.replace(" ", "\0"))
        for t in value.split():
            t = t.replace("\0", " ")
            if tokens and tokens[-1][0] in ("-I", "-isystem"):  # "-isystem $(X)/include": the path is the next word
                tokens[-1] = (tokens[-1][0] + t, tokens[-1][1])
            else:
                tokens.append((t, own))
    return tokens


def _include(flag: str, path: str, env: Mapping[str, str]) -> str | None:
    """The flag with its variable substituted, or None when it can't be used."""
    m = VAR.match(path)
    if m is None:
        return None
    name = m["a"] or m["b"]
    return f"{flag}{env[name]}{m['rest']}" if name in env else None


def cppflags(text: str, env: Mapping[str, str]) -> tuple[list[str], list[str]]:
    """(flags to add, flags not understood), from every AM_CPPFLAGS and AM_CXXFLAGS line, inside if blocks too, in
    order, once each."""
    flags: list[str] = []
    unknown: list[str] = []
    for t, own in _tokens(text):
        include = next((f for f in ("-isystem", "-I") if t.startswith(f)), None)
        out: list[str] = []
        if t in OWN_AGAIN:
            continue
        if not own:
            bad = t
        elif t in GEANT4_CONFIG:
            g4 = env.get("G4_MAIN")
            out, bad = ([f"-isystem{g4}/include", f"-isystem{g4}/include/Geant4"], None) if g4 else ([], t)
        elif t.startswith("-D") or t == "-fopenmp":
            out, bad = [t], None
        elif include and t[len(include) :].startswith(COVERED):
            continue
        elif include:
            one = _include(include, t[len(include) :], env)
            out, bad = ([one], None) if one else ([], t)
        else:
            bad = t
        flags += [f for f in out if f not in flags]
        if bad and bad not in unknown:
            unknown.append(bad)
    return flags, unknown


def finds(text: str, extension: str) -> bool:
    """The Makefile.am finds its files of this kind, $(wildcard $(srcdir)/*.cc), instead of listing them. Which of
    them a $(filter-out ...) drops is not worked out."""
    folder = r"(?:\$[({]srcdir[)}]/)?"
    return re.search(rf"^[^#\n]*\$[({{]wildcard\s+{folder}\*{re.escape(extension)}[)}}]", text, re.M) is not None


def is_built(name: str, text: str) -> bool:
    """name (e.g. PHActsGSF.cc) appears in the Makefile.am as a whole file name, not inside a longer one, or the
    Makefile.am takes every .cc of its folder."""
    if finds(text, ".cc"):
        return True
    return re.search(rf"(?:^|[\s/=(]){re.escape(name)}(?=$|[\s\\)])", text, re.M) is not None
