"""Reads the file the watcher module (csdebug/runtime/watcher.cc) writes while a macro runs."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Watched:
    events: int
    modules: dict[str, str]  # module name -> C++ class, every one registered
    ran: dict[str, str]  # those with time > 0
    libs: list[str]
    ended: bool  # the watcher's End() was reached


def read_watch(text: str) -> Watched:
    events, ended = 0, False
    modules: dict[str, str] = {}
    ran: dict[str, str] = {}
    libs: list[str] = []
    # only whole lines: what follows the last newline was cut off, and a cut path or class still looks like one
    for line in text.split("\n")[:-1]:
        parts = line.split(None, 2)  # a class name may hold spaces (a template)
        match parts[:1]:
            case ["CSDEBUG_EVENTS"] if len(parts) == 2 and parts[1].isdecimal():
                events = int(parts[1])
            case ["CSDEBUG_MODULE"] if len(parts) == 3:
                modules[parts[1]] = parts[2]
            case ["CSDEBUG_RAN"] if len(parts) == 3:
                ran[parts[1]] = parts[2]
            case ["CSDEBUG_LIB"] if len(parts) > 1:
                libs.append(line.split(" ", 1)[1].strip())
            case ["CSDEBUG_END"]:
                ended = True
    return Watched(events, modules, ran, libs, ended)
