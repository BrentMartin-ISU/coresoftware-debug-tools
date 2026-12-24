"""csdebug/full/frames.py: names for the frames UBSan could not name."""

import os
import re
import shutil
import subprocess

import pytest

from csdebug.full import frames
from csdebug.runtime import report

HEAD = "/gcc/array:208:1: runtime error: libstdc++ assertion 'n' failed in T& f()\n"
LOG = (
    HEAD
    + "    #0 0x7f01 in <null> (/s/libjet.so.0+0x30b4d5) (BuildId: ab12)\n"
    + "    #1 0x7f02  (/s/libf4a.so+0x1f) (BuildId: cd34)\n"
    + "    #2 0x7f03 in main /root/rmain.cxx:84\n"
    + "    #3 0x7f04 in <null> (<unknown module>)\n"
)


def _fake(monkeypatch, answers):
    """addr2line replaced: `answers` maps a library to its output, or to the exception it raises."""
    calls = {}

    def run(command, **kwargs):
        calls[command[-1]] = kwargs["input"].split()
        answer = answers[command[-1]]
        if isinstance(answer, Exception):
            raise answer
        return subprocess.CompletedProcess(command, 0 if answer else 1, answer, "bad file")

    monkeypatch.setattr(frames.subprocess, "run", run)
    return calls


def test_named(monkeypatch):
    inlined = (
        "0x000000000030b4d4\nstd::array<T, 64ul>::operator[](unsigned long)\n/gcc/array:208 (discriminator 4)\n"
        "Filter::ApplyFilter(Node*)\n/c/pkg/Filter.cc:103\n"
    )
    calls = _fake(monkeypatch, {"/s/libjet.so.0": inlined, "/s/libf4a.so": "0x1e\nMod::process_event(Node*)\n??:0\n"})
    (got, other), problems = frames.named([LOG + LOG, "nothing here\n"], {})
    assert problems == [] and other == "nothing here\n"
    assert calls == {"/s/libjet.so.0": ["0x30b4d4"], "/s/libf4a.so": ["0x1e"]}  # one byte back; each asked once
    first, second = report.parse_ubsan(got)
    assert first == second
    assert [(f.path, f.line, f.message) for f in first.frames] == [
        ("/gcc/array", 208, "std::array<T, 64ul>::operator[](unsigned long)"),
        ("/c/pkg/Filter.cc", 103, "Filter::ApplyFilter(Node*)"),
        ("", 0, "Mod::process_event(Node*) (/s/libf4a.so+0x1f)"),  # no line known: the function still helps
        ("/root/rmain.cxx", 84, "main"),
        ("", 0, "<null> (<unknown module>)"),
    ]
    assert report.module_of(first.frames) == "Mod"


@pytest.mark.parametrize(
    "answer", ["", FileNotFoundError(2, "no addr2line"), subprocess.TimeoutExpired("addr2line", 1)]
)
def test_a_library_that_fails_is_named_and_the_rest_goes_on(monkeypatch, answer):
    _fake(monkeypatch, {"/s/libjet.so.0": answer, "/s/libf4a.so": "0x1e\nf()\n/c/f.cc:7\n"})
    (got,), problems = frames.named([LOG], {})
    (one,) = report.parse_ubsan(got)
    assert one.frames[0].path == "" and "libjet.so.0" in one.frames[0].message
    assert (one.frames[1].path, one.frames[1].line) == ("/c/f.cc", 7)
    assert len(problems) == 1 and "libjet.so.0" in problems[0]


def test_unknown_address_is_left_alone(monkeypatch):
    unknown = "0x1\n??\n??:0\n"
    _fake(monkeypatch, {"/s/libjet.so.0": unknown, "/s/libf4a.so": unknown})
    assert frames.named([LOG], {}) == ([LOG], [])


def test_nothing_to_name_runs_nothing(monkeypatch):
    monkeypatch.setattr(frames.subprocess, "run", lambda *a, **k: pytest.fail("ran anyway"))
    assert frames.named([HEAD, ""], {}) == ([HEAD, ""], [])


@pytest.mark.skipif(not (shutil.which("g++") and shutil.which("addr2line")), reason="needs g++ and addr2line")
def test_real_library(tmp_path):
    source, lib = tmp_path / "a.cc", tmp_path / "liba.so"
    source.write_text("void hit();\nvoid outer()\n{\n  hit();\n  hit();\n}\n")
    command = ["g++", "-g", "-O0", "-fPIC", "-shared", "-o", str(lib), str(source)]
    subprocess.run(command, check=True, timeout=60)
    code = subprocess.run(["objdump", "-d", str(lib)], capture_output=True, text=True, check=True, timeout=60).stdout
    outer = code.split("<_Z5outerv>:", 1)[1].splitlines()
    after = next(outer[i + 1] for i, line in enumerate(outer) if "call" in line)  # the first call's return address
    address = re.match(r"\s*([0-9a-f]+):", after)
    assert address
    log = f"{HEAD}    #0 0x7f01  ({lib}+0x{address[1]}) (BuildId: ab)\n"
    (got,), problems = frames.named([log], dict(os.environ))
    (frame,) = report.parse_ubsan(got)[0].frames
    assert (frame.path, frame.line, frame.message, problems) == (str(source), 4, "outer()", [])
