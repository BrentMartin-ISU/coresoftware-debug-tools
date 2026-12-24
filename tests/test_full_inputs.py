"""csdebug/full/inputs.py: the catalog query and the check that a file can be read. No catalog here: isql is replaced."""

import os
import subprocess
import sys
import time

import pytest

from csdebug.full import inputs
from csdebug.full.table import Run

RUN = Run(79513, {"DST_STREAMING_EVENT": "ana561_v001", "BAD": "x'; drop", "DST_CALO": "pro_v1"})


@pytest.fixture
def isql(monkeypatch):
    """isql replaced: set .answer to its output, or to the exception to raise; .calls holds (command, query, env)."""

    class Fake:
        answer: str | Exception = ""
        code = 0
        errors = ""
        calls: list = []

    fake = Fake()
    fake.calls = []

    def run(command, **kwargs):
        fake.calls.append((command, kwargs["input"], kwargs["env"]))
        if isinstance(fake.answer, Exception):
            raise fake.answer
        return subprocess.CompletedProcess(command, fake.code, fake.answer, fake.errors)

    monkeypatch.setattr(inputs.subprocess, "run", run)
    return fake


def test_query(isql):
    isql.answer = "b.root|/sphenix/x/b.root\n\na.root|/sphenix/x/a.root\n"
    known = {}
    got = inputs.find(RUN, "DST_STREAMING_EVENT", {"A": "1"}, known)
    assert got == ["/sphenix/x/a.root", "/sphenix/x/b.root"]
    ((command, query, env),) = isql.calls
    assert command == ["isql", "FileCatalog_read", "-b", "-d|"] and env == {"A": "1"}
    assert query.count("\n") == 1 and query.endswith(";\n")  # isql runs each line by itself
    for part in ("d.runnumber=79513", "d.segment=0", "d.tag='ana561_v001'", "d.dsttype='DST_STREAMING_EVENT'"):
        assert part in query
    assert r"d.dsttype like 'DST\_STREAMING\_EVENT\_%'" in query  # a bare _ would match any character
    assert inputs.find(RUN, "DST_STREAMING_EVENT", {}, known) == got
    assert len(isql.calls) == 1  # known by now


def test_known_is_used(isql):
    known = {}
    isql.answer = "a|/x/a\n"
    inputs.find(RUN, "DST_CALO", {}, known)
    other_tag = Run(79513, {"DST_CALO": "pro_v2"})
    inputs.find(other_tag, "DST_CALO", {}, known)
    assert len(isql.calls) == 2 and len(known) == 2  # another production is another list


def test_one_copy_of_each_file(isql):
    isql.answer = "a|/z/a\na|/b/a\nb|/z/b\n"
    assert inputs.find(RUN, "DST_CALO", {}, {}) == ["/b/a", "/z/b"]


@pytest.mark.parametrize(
    "wanted",
    [
        "DST'x",
        "",
        "DST CALO",
        "raw:",
        "raw:../GL1",
        "raw:tpc/",
        "raw:tpc/a/b",
        "raw:tpc/../x",
        "DST_X/a",
        "BAD",
        "NO_TAG",
    ],
)
def test_names_are_checked(isql, wanted):
    with pytest.raises(inputs.InputError, match="79513"):
        inputs.find(RUN, wanted, {}, {})
    assert isql.calls == []


@pytest.mark.parametrize(
    "answer, code",
    [
        ("", 0),
        ("a|/x/a\n", 1),
        ("a|\n", 0),  # in the catalog, but no file is
        ("a|/x/a\nnonsense\n", 0),
        (subprocess.TimeoutExpired("isql", 60), 0),
        (FileNotFoundError(2, "no isql"), 0),
    ],
)
def test_errors(isql, answer, code):
    isql.answer, isql.code = answer, code
    known = {}
    with pytest.raises(inputs.InputError, match="79513.*DST_CALO"):
        inputs.find(RUN, "DST_CALO", {}, known)
    assert known == {}


def test_refused_query(isql):
    isql.errors = "[ISQL]ERROR: Could not SQLExecute\n"  # and exit 0, as the real one does
    with pytest.raises(inputs.InputError, match="isql failed.*SQLExecute"):
        inputs.find(RUN, "DST_CALO", {}, {})


def test_raw_part(isql, tmp_path, monkeypatch):
    monkeypatch.setattr(inputs, "RAW", tmp_path)
    folder = tmp_path / "tpc" / "physics"
    folder.mkdir(parents=True)
    for name in (
        "TPC_ebdc00_0_physics",
        "TPC_ebdc00_1_physics",
        "TPC_ebdc10_0_physics",
        "physics_intt1",
        "physics_intt11",
    ):
        for run in ("00079513-0000", "00079514-0000", "00079513-0001"):
            (folder / f"{name}-{run}.evt").write_text("x")
    known: dict = {}
    for part, name in (("ebdc00_0", "TPC_ebdc00_0_physics"), ("intt1", "physics_intt1")):
        assert inputs.find(RUN, f"raw:tpc/{part}", {}, known) == [str(folder / f"{name}-00079513-0000.evt")]
    assert list(known) == ["79513 raw:tpc/ebdc00_0", "79513 raw:tpc/intt1"]


def test_raw(isql, tmp_path, monkeypatch):
    monkeypatch.setattr(inputs, "RAW", tmp_path)
    folder = tmp_path / "GL1" / "physics"
    folder.mkdir(parents=True)
    for name in ("b-00079513-0000.evt", "a-00079513-0000.evt", "a-00079513-0001.evt", "a-00079514-0000.evt"):
        (folder / name).write_text("x")
    want = [str(folder / "a-00079513-0000.evt"), str(folder / "b-00079513-0000.evt")]
    assert inputs.find(RUN, "raw:GL1", {}, {}) == want
    with pytest.raises(inputs.InputError, match="raw:TPOT"):
        inputs.find(RUN, "raw:TPOT", {}, {})
    assert isql.calls == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX: head, named pipes")
def test_unreadable(tmp_path):
    good, empty, pipe = tmp_path / "-good", tmp_path / "empty", tmp_path / "pipe"
    good.write_text("x")
    empty.write_text("")
    os.mkfifo(pipe)  # opening it hangs, as a file on a dead server does
    gone = tmp_path / "gone"
    start = time.monotonic()
    paths = [str(p) for p in (good, empty, pipe, gone)]
    assert inputs.unreadable(paths, seconds=1) == [str(empty), str(pipe), str(gone)]
    assert time.monotonic() - start < 8
    assert inputs.unreadable([]) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX")
def test_a_check_that_cannot_be_killed_is_left(monkeypatch):
    # a process waiting for a dead disk ignores even SIGKILL: waiting for it would hang us too
    class Stuck:
        returncode = None

        def communicate(self, timeout=None):
            assert timeout is not None
            raise subprocess.TimeoutExpired("head", timeout)

        def kill(self):
            pass

    monkeypatch.setattr(inputs.subprocess, "Popen", lambda *a, **k: Stuck())
    assert inputs.unreadable(["/x"], seconds=0.1) == ["/x"]
