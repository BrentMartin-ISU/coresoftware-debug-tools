"""csdebug/full/watch.py: reads the file the watcher module writes during a macro's run (text written by hand)."""

from csdebug.full import watch

TEXT = """CSDEBUG_EVENTS 3
CSDEBUG_MODULE MBDRECO MbdReco
CSDEBUG_MODULE HIST Fill<int, 3>
CSDEBUG_RAN MBDRECO MbdReco
CSDEBUG_LIB /a/lib/libmbd.so
CSDEBUG_END
"""


def test_read_watch():
    got = watch.read_watch(TEXT)
    modules = {"MBDRECO": "MbdReco", "HIST": "Fill<int, 3>"}
    assert got == watch.Watched(3, modules, {"MBDRECO": "MbdReco"}, ["/a/lib/libmbd.so"], True)


def test_read_watch_cut_off_and_empty():
    assert watch.read_watch("CSDEBUG_EVENTS 2\nCSDEBUG_RAN MBD") == watch.Watched(2, {}, {}, [], False)
    assert watch.read_watch("") == watch.Watched(0, {}, {}, [], False)


def test_read_watch_skips_a_cut_off_last_line():
    # cut inside a name, the line still has all its parts: only its missing newline tells
    assert watch.read_watch("CSDEBUG_EVENTS 2\nCSDEBUG_LIB /a/lib/libm").libs == []
    assert watch.read_watch("CSDEBUG_EVENTS\nCSDEBUG_EVENTS x\n").events == 0
