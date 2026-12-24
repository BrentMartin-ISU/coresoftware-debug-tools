"""chains/full/macros.toml, the macros the full run knows, and the text of a macro: its parameters, the arguments we
pass, and what keeps it from running."""

import math
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Run:
    number: int
    tags: dict[str, str]  # DST type -> production tag


@dataclass(frozen=True)
class Macro:  # one [[macro]] entry, one key per field
    path: str  # in the macros repository
    args: dict[str, object]  # parameter name -> value
    input: str | None  # a run of the table
    events: int | None  # None: the macro fixes its own count
    hours: float
    memory_mib: int
    lists: dict[str, str]  # file name in the job's folder -> type
    main: bool
    reviewed: str  # why it is safe although problem() would refuse it
    skip: str  # why it isn't run


@dataclass(frozen=True)
class Table:
    commit: str
    runs: dict[str, Run]
    macros: dict[str, Macro]


# "raw:tpc/ebdc00_0" is one part of a detector
TYPE = r"(?:raw:[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)?|[A-Za-z0-9_]+)"
PLACEHOLDER = re.compile(rf"\{{(?:(events)|(file|list):({TYPE}))\}}")
# what a macro entry may hold: key -> the types of its value
KEYS = {
    "path": (str,),
    "args": (dict,),
    "input": (str,),
    "events": (int, str),
    "hours": (int, float),
    "memory_mib": (int,),
    "lists": (dict,),
    "main": (bool,),
    "reviewed": (str,),
    "skip": (str,),
}


def _checked(where: str, data: object, keys: dict[str, tuple[type, ...]]) -> dict:
    """`data` as a table holding only `keys`, each of one of its types."""
    if not isinstance(data, dict):
        raise ValueError(f"{where} is not a table")
    for key, value in data.items():
        if key not in keys:
            raise ValueError(f"{where}: unknown key {key!r}")
        if type(value) not in keys[key]:  # not isinstance: true is no number
            raise ValueError(f"{where}: wrong type of value for {key}")
    return data


def _run(name: str, data: object) -> Run:
    data = _checked(f"run {name}", data, {"number": (int,), "tags": (dict,)})
    if "number" not in data:
        raise ValueError(f"run {name}: no number")
    tags = data.get("tags", {})
    _checked(f"run {name}: tags", tags, dict.fromkeys(tags, (str,)))
    return Run(data["number"], tags)


def _types_used(where: str, args: dict, lists: dict) -> list[str]:
    """The file types the values name; ValueError for a value that can't be passed."""
    used = []
    for name, value in args.items():
        if type(value) not in (str, int, float, bool) or (type(value) is float and not math.isfinite(value)):
            raise ValueError(f"{where}: argument {name}: wrong type of value")
        if not isinstance(value, str):
            continue
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError(f"{where}: argument {name}: control character")
        if placeholder := PLACEHOLDER.fullmatch(value):
            used += [placeholder[3]] if placeholder[3] else []
        elif re.search(r"\{(events\}|file:|list:)", value):
            raise ValueError(f"{where}: argument {name}: a placeholder inside other text, or with a bad type")
    for name, kind in lists.items():
        if name in ("", ".", "..") or "/" in name:
            raise ValueError(f"{where}: list name {name!r} is not a file name")
        if not isinstance(kind, str) or not re.fullmatch(TYPE, kind):
            raise ValueError(f"{where}: list {name}: {kind!r} is not a file type")
        used.append(kind)
    return used


def _macro(number: int, data: object, runs: dict[str, Run]) -> Macro:
    where = f"macro {number}"
    if isinstance(data, dict) and isinstance(data.get("path"), str):
        where = f"macro {data['path']}"
    data = _checked(where, data, KEYS)
    path = data.get("path", "")
    if not path:
        raise ValueError(f"{where}: no path")
    if path.startswith("/") or ".." in path.split("/"):
        raise ValueError(f"{where}: the path must be relative, without '..'")
    source = data.get("input")
    if source is not None and source not in runs:
        raise ValueError(f"{where}: no run {source!r}")
    events = data.get("events", 5 if source is None else 100)
    if isinstance(events, str):
        if events != "macro":
            raise ValueError(f'{where}: events is a number or "macro"')
        events = None
    for key in ("hours", "memory_mib"):
        if not data.get(key, 1) > 0:
            raise ValueError(f"{where}: {key} must be above 0")
    args, lists = data.get("args", {}), data.get("lists", {})
    for kind in _types_used(where, args, lists):
        if source is None:
            raise ValueError(f"{where}: {kind} is used without an input")
        if not kind.startswith("raw:") and kind not in runs[source].tags:
            raise ValueError(f"{where}: run {source} has no tag for {kind}")
    return Macro(
        path=path,
        args=args,
        input=source,
        events=events,
        hours=data.get("hours", 2),
        memory_mib=data.get("memory_mib", 8192),
        lists=lists,
        main=data.get("main", False),
        reviewed=data.get("reviewed", ""),
        skip=data.get("skip", ""),
    )


def load_table(path: Path) -> Table:
    """The committed table; ValueError naming the file and the problem."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        data = _checked("the file", data, {"commit": (str,), "runs": (dict,), "macro": (list,)})
        commit = data.get("commit", "")
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise ValueError("commit must be 40 hex digits")
        runs = {name: _run(name, one) for name, one in data.get("runs", {}).items()}
        macros: dict[str, Macro] = {}
        for number, entry in enumerate(data.get("macro", []), 1):
            macro = _macro(number, entry, runs)
            if macro.path in macros:
                raise ValueError(f"macro {macro.path} is listed twice")
            macros[macro.path] = macro
    except (OSError, ValueError) as e:
        raise ValueError(f"{path}: {e}") from None
    return Table(commit, runs, macros)


# comments and literals, whichever starts first: "//" inside a string is part of the string
TOKEN = re.compile(
    r"""//(?:\\\n|[^\n])*|/\*.*?(?:\*/|\Z)|R"([^ ()\\\n]*)\(.*?\)\1"|"(?:\\.|[^"\\\n])*"|'(?:\\.[^'\n]*|[^'\\\n])'""",
    re.DOTALL,
)


def _masked(text: str) -> tuple[str, str]:
    """(the text with comments blanked, the same with the inside of literals blanked too), both as long as `text`, so
    a place in one is the same place in the others."""

    def blank(part: str) -> str:
        return re.sub(r"[^\n]", " ", part)

    def no_comment(m: re.Match) -> str:
        return blank(m[0]) if m[0].startswith("/") else m[0]

    def no_literal(m: re.Match) -> str:
        return blank(m[0]) if m[0].startswith("/") else m[0][0] + blank(m[0][1:-1]) + m[0][-1]

    return TOKEN.sub(no_comment, text), TOKEN.sub(no_literal, text)


def _template_end(bare: str, start: int) -> int | None:
    """The ">" closing the template list opened at `start`; None when that "<" is a comparison or a shift."""
    if not re.search(r"\w\s*\Z", bare[max(0, start - 80) : start]):
        return None
    depth = 0
    for i in range(start, len(bare)):
        c = bare[i]
        if c == "<":
            depth += 1
        elif c == ">":
            depth -= 1
            if depth == 0:
                return i
        elif not (c.isalnum() or c.isspace() or c in "_:,*&[]()"):
            return None
    return None


def _split(bare: str, start: int) -> tuple[list[tuple[int, int]], int] | None:
    """The span of each parameter of the list opened by the "(" at `start`, and where its ")" is."""
    spans, depth, begin, i = [], 0, start + 1, start + 1
    while i < len(bare):
        c = bare[i]
        if c == "<" and (end := _template_end(bare, i)) is not None:
            i = end
        elif c in "([{":
            depth += 1
        elif c in ")]}" and depth:
            depth -= 1
        elif c == ")":
            return [*spans, (begin, i)], i
        elif c == "," and depth == 0:
            spans.append((begin, i))
            begin = i + 1
        i += 1
    return None


# words that end a type, never a parameter's name
BUILTIN = {"bool", "char", "short", "int", "long", "float", "double", "unsigned", "signed", "size_t"}


def _name(declared: str) -> str:
    """The parameter's name; "" when it has none, as in `int /*run*/`."""
    word = re.search(r"(\w+)\s*(?:\[[^\]]*\]\s*)*\Z", declared)
    if not word or word[1] in BUILTIN:
        return ""
    before = declared[: word.start()].rstrip()
    return "" if before in ("", "const") or before.endswith("::") else word[1]


def parameters(text: str, name: str) -> list[tuple[str, str | None]] | None:
    """(name or "", default text or None) of each parameter of the definition of `name`; None: no such definition."""
    code, bare = _masked(text)
    for found in re.finditer(rf"\b{re.escape(name)}\s*\(", bare):
        split = _split(bare, found.end() - 1)
        if split is None or not re.compile(r"\s*\{").match(bare, split[1] + 1):  # a call, or only declared
            continue
        result = []
        for begin, end in split[0]:
            equals = bare.find("=", begin, end)
            declared = bare[begin : end if equals < 0 else equals].strip()
            if declared in ("", "void"):
                continue
            default = None if equals < 0 else re.sub(r"\s*\n\s*", " ", code[equals + 1 : end].strip())
            result.append((_name(declared), default))
        return result
    return None


def _quoted(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _value(macro: Macro, value: object, files: dict[str, list[str]], lists: dict[str, list[str]]) -> str:
    """One argument as C++ text; a list file it needs is added to `lists`."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if not isinstance(value, str):
        return repr(value)
    placeholder = PLACEHOLDER.fullmatch(value)
    if not placeholder:
        return _quoted(value)
    events, how, kind = placeholder.groups()
    if events:
        if macro.events is None:
            raise ValueError('{events} is used but events is "macro"')
        return str(macro.events)
    found = _files(files, kind)
    if how == "list":
        name = f"{re.sub('[:/]', '_', kind)}.list"
        lists[name] = found
        return _quoted(name)
    if len(found) != 1:
        raise ValueError(f"{{file:{kind}}} needs one file, there are {len(found)}")
    return _quoted(found[0])


def _files(files: dict[str, list[str]], kind: str) -> list[str]:
    if kind not in files:
        raise ValueError(f"no files of type {kind}")
    return files[kind]


def arguments(macro: Macro, params: list[tuple[str, str | None]], files: dict[str, list[str]]) -> tuple[str, dict]:
    """(the C++ text between the parentheses, the list files to write). Arguments go by name; a parameter before the
    last named one keeps the macro's default, written out. ValueError when that can't be done."""
    names = [name for name, _ in params]
    if unknown := sorted(set(macro.args) - set(names)):
        raise ValueError(f"no parameter {', '.join(unknown)}")
    last = max((names.index(name) for name in macro.args), default=-1)
    lists: dict[str, list[str]] = {}
    values = []
    for name, default in params[: last + 1]:
        if name in macro.args:
            values.append(_value(macro, macro.args[name], files, lists))
        elif default is None:
            raise ValueError(f"parameter {name} has neither a value nor a default")
        else:
            values.append(default)
    for name, kind in macro.lists.items():
        lists[name] = _files(files, kind)
    return ", ".join(values), lists


OUTSIDE = {
    "system": r"\bsystem\s*\(",
    "gSystem->Exec": r"\bgSystem\s*->\s*Exec\s*\(",
    "popen": r"\bpopen\s*\(",
    "mkdir": r"\bmkdir\s*\(",
}


def writes_outside(text: str) -> list[str]:
    """The calls in `text` that can write outside the job's folder. A text check, not a wall."""
    bare = _masked(text)[1]
    return [name for name, pattern in OUTSIDE.items() if re.search(pattern, bare)]


def problem(macro: Macro, text: str) -> str:
    """Why the macro whose source is `text` can't run with this entry; "" when it can."""
    if macro.skip:
        return macro.skip
    if macro.events is not None:
        if macro.events < 1:
            return "events must be at least 1"
        if "{events}" not in macro.args.values():
            return 'no argument takes {events}, and events is not "macro"'
    function = Path(macro.path).stem
    params = parameters(text, function)
    if params is None:
        return f"no function {function}"
    for name, default in params:
        if default is None and name not in macro.args:
            return f"parameter {name} has neither a value nor a default"
    try:
        # any file will do: only the entry and the names are checked here
        kinds = [m[3] for v in macro.args.values() if isinstance(v, str) and (m := PLACEHOLDER.fullmatch(v))]
        arguments(macro, params, dict.fromkeys([*kinds, *macro.lists.values()], ["file"]))
    except ValueError as e:
        return str(e)
    if macro.reviewed:
        return ""
    if calls := writes_outside(text):
        return f"may write outside the job's folder ({', '.join(calls)}); needs reviewed"
    for name, default in params:
        if name not in macro.args and default is not None and '"/' in default:
            return f"parameter {name} defaults to the absolute path {default}; needs reviewed"
    return ""


def runnable(root: Path) -> list[str]:
    """Every .C under `root`, outside common/, that names Fun4AllServer."""
    found = []
    for path in root.rglob("*.C"):
        relative = path.relative_to(root)
        if relative.parts[0] != "common" and "Fun4AllServer" in path.read_text(encoding="utf-8", errors="replace"):
            found.append(relative.as_posix())
    return sorted(found)
