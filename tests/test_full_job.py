"""csdebug/full/job.py: one macro under limits, and the result.json it always leaves."""

import json
import os
import sys
import time
from dataclasses import asdict, replace
from pathlib import Path

import pytest
from test_runtime_run import _alive

from csdebug import full
from csdebug.full import job, watch

pytestmark = pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="Linux only: reads /proc")

OK = job.Ended(0, "", 900)
SEEN = watch.Watched(100, {}, {}, [], True)


@pytest.mark.parametrize(
    "canary, ended, watched, asked, want",
    [
        (True, OK, SEEN, 100, "ran"),
        (True, OK, SEEN, 0, "ran"),
        (False, OK, SEEN, 100, "not checked"),
        (True, job.Ended(None, "time", 1), SEEN, 100, "stopped early"),
        (True, job.Ended(None, "memory", 1), SEEN, 100, "stopped early"),
        (True, job.Ended(1, "", 1), SEEN, 100, "failed"),
        (True, job.Ended(-11, "", 1), SEEN, 100, "failed"),
        (True, OK, replace(SEEN, ended=False), 100, "failed"),
        (True, OK, replace(SEEN, events=0), 100, "no events"),
        (True, OK, replace(SEEN, events=40), 100, "cut short"),
        (False, job.Ended(3, "", 1), SEEN, 100, "failed"),  # start.C could not load the canary
    ],
)
def test_macro_status(canary, ended, watched, asked, want):
    status, reason = job.macro_status(canary, ended, watched, asked)
    assert status == want
    assert canary or "canary" in reason  # it is never left unsaid that nothing was checked


def test_coverage(tmp_path):
    install = tmp_path / "install"
    libs = [f"{install}/lib/{name}.so.0" for name in ("libran", "libplain", "libidle", "libboth", "libhalf1")]
    libs += ["/rel/lib/libboth.so", "/rel/lib/libcopy.so"]
    watched = watch.Watched(1, {}, {"m": "Mine"}, libs, True)
    libraries = {
        "ran": ["libran"],
        "plain": ["libplain"],
        "idle": ["libidle"],
        "copy": ["libcopy"],
        "gone": ["libgone"],
        "both": ["libboth"],
        "half": ["libhalf1", "libhalf2"],
        "bare": [],
    }
    classes = {"Mine": "ran", "Idle": "idle"}
    assert job.coverage(list(libraries), watched, install, libraries, classes) == {
        "ran": "ran",
        "plain": "loaded, a library",
        "idle": "loaded, no module seen running",
        "copy": "release copy",
        "gone": "not loaded",
        "both": "release copy",
        "half": "loaded, a library",
        "bare": "not loaded",
    }


def _gone(pid: int) -> bool:
    for _ in range(20):  # the kill is sent; give the system a moment
        if not _alive(pid):
            return True
        time.sleep(0.1)
    return False


ENV = {"PATH": os.environ["PATH"]}


def test_guarded_time(tmp_path):
    start = time.monotonic()
    got = job.guarded(["sh", "-c", "sleep 60 & echo $! > pid; wait"], tmp_path, ENV, tmp_path / "log", 1, 4096)
    assert (got.code, got.stopped) == (None, "time") and time.monotonic() - start < 10
    assert _gone(int((tmp_path / "pid").read_text()))


def test_guarded_leaves_nothing_behind_a_normal_end(tmp_path):
    got = job.guarded(["sh", "-c", "sleep 60 & echo $! > pid; echo hi; exit 3"], tmp_path, ENV, tmp_path / "log", 9, 99)
    assert (got.code, got.stopped) == (3, "")
    assert (tmp_path / "log").read_text() == "hi\n"
    assert _gone(int((tmp_path / "pid").read_text()))


def test_guarded_memory(tmp_path):
    # a grandchild holds it: the whole session is added up
    hold = "import time; x = bytearray(b'x') * (300 << 20); time.sleep(30)"
    command = ["sh", "-c", '"$0" -c "$1" & echo $! > pid; wait', sys.executable, hold]
    got = job.guarded(command, tmp_path, ENV, tmp_path / "log", 20, 100)
    assert (got.code, got.stopped) == (None, "memory") and got.peak_mib >= 100
    assert _gone(int((tmp_path / "pid").read_text()))


def test_trimmed_copy(tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    data = bytes(range(100))
    src.write_bytes(data)
    assert job.trimmed_copy(src, dst, cap=20) is True
    got = dst.read_bytes()
    assert got.startswith(data[:10] + b"\n") and got.endswith(b"\n" + data[-10:])
    assert b"80 bytes cut" in got
    src.write_bytes(data[:20])
    assert job.trimmed_copy(src, dst, cap=20) is False
    assert dst.read_bytes() == data[:20]


def _spec(tmp_path) -> job.JobSpec:
    """A snapshot, a frozen source with one built package and one that failed, and the spec naming them."""
    source = tmp_path / "source"
    (source / "pkg").mkdir(parents=True)
    (source / "pkg" / "Makefile.am").write_text("lib_LTLIBRARIES = libpkg.la\n")
    (source / "pkg" / "Mine.h").write_text("class Mine : public SubsysReco\n{\n};\n")
    (tmp_path / "snap").mkdir()
    built = {"release": "ana.1", "packages": {"pkg": {"state": "built"}, "bad": {"state": "failed"}}}
    built["mixed"] = {"pkg": ["x/X.h"]}
    (tmp_path / "snap" / "build.json").write_text(json.dumps(built))
    return job.JobSpec(
        name="a__M",
        macro=str(tmp_path / "macros" / "a" / "M.C"),
        macros=str(tmp_path / "macros"),
        arguments='100, "x"',
        events=100,
        lists={"in.list": ["one", "two"]},
        snapshot=str(tmp_path / "snap"),
        source=str(source),
        prefix=str(tmp_path / "compiled"),
        out=str(tmp_path / "out"),
        seconds=60,
        memory_mib=1000,
    )


def _stack(monkeypatch, tmp_path):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setenv("_CONDOR_SCRATCH_DIR", str(scratch))
    monkeypatch.setattr(job.stack, "stack_env", lambda release: {"ROOT_INCLUDE_PATH": "/stack/include", "R": release})
    return scratch


def _result(tmp_path) -> dict:
    assert not (tmp_path / "out" / "result.json.part").exists()
    return json.loads((tmp_path / "out" / "result.json").read_text(encoding="utf-8"))


def test_run_job_writes_a_result(tmp_path, monkeypatch):
    spec = _spec(tmp_path)
    scratch = _stack(monkeypatch, tmp_path)
    install = tmp_path / "snap" / "install"
    seen = {}

    def fake(command, cwd, env, log, seconds, memory_mib):
        seen.update(command=command, env=env, cwd=cwd, limits=(seconds, memory_mib))
        seen["list"] = (cwd / "in.list").read_text()
        log.write_text("hello\n")
        Path(env["CSDEBUG_WATCH_FILE"]).write_text(
            f"CSDEBUG_EVENTS 100\nCSDEBUG_RAN m Mine\nCSDEBUG_LIB {install}/lib/libpkg.so\nCSDEBUG_END\n"
        )
        (cwd / "ubsan.1").write_text(
            "/c/csdebug/runtime/canary.cc:9:5: runtime error: signed integer overflow\n"
            f"{tmp_path}/compiled/pkg/A.cc:4:2: runtime error: load of null pointer of type 'int'\n"
        )
        return job.Ended(0, "", 321)

    monkeypatch.setattr(job, "guarded", fake)
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "ubsan.9").write_text("an earlier try's")
    assert job.run_job(spec) == 0
    got = _result(tmp_path)
    assert (got["name"], got["status"], got["events"], got["asked"], got["peak_mib"]) == (
        "a__M",
        "ran",
        100,
        100,
        321,
    )
    assert got["packages"] == {"pkg": "ran", "bad": "did not build"}
    (finding,) = got["findings"]
    assert (finding["file"], finding["line"]) == ("pkg/A.cc", 4)
    assert got["rows"] == [{"count": 1, "modules": [], "suspect": True, "lines": [4]}]
    assert got["quieted"] == {"canary": 1}
    assert got["capped"] is False and got["cut"] is False and got["seconds"] >= 0
    start = str(Path(job.__file__).parents[1] / "runtime" / "start.C")
    assert seen["command"] == ["root.exe", "-b", "-q", start, f'{spec.macro}(100, "x")']
    assert seen["limits"] == (60, 1000) and seen["list"] == "one\ntwo\n"
    env = seen["env"]
    assert env["R"] == "ana.1"
    assert env["ROOT_INCLUDE_PATH"].split(":") == [
        f"{install}/include",
        str(tmp_path / "macros" / "a"),
        str(tmp_path / "macros" / "common"),
        "/stack/include",
    ]
    assert env["CSDEBUG_CANARY"] == f"{install}/lib/libcsdebug_canary.so"
    assert env["CSDEBUG_WATCHER"] == f"{install}/lib/libcsdebug_watcher.so"
    assert seen["cwd"].parent == scratch and not seen["cwd"].exists()
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["result.json", "root.log", "ubsan.1", "watch.txt"]


def test_missing_root_is_a_result(tmp_path, monkeypatch):
    spec = _spec(tmp_path)
    scratch = _stack(monkeypatch, tmp_path)

    def no_root(*args):
        raise FileNotFoundError(2, "No such file or directory", "root.exe")

    monkeypatch.setattr(job, "guarded", no_root)
    assert job.run_job(spec) == 0
    got = _result(tmp_path)
    assert got["status"] == "failed" and "root.exe" in got["reason"]
    assert not any(scratch.iterdir())


def test_unnamed_frames_are_looked_up(tmp_path, monkeypatch):
    spec = _spec(tmp_path)
    _stack(monkeypatch, tmp_path)

    def fake(command, cwd, env, log, seconds, memory_mib):
        log.write_text("")
        (cwd / "ubsan.assert").write_text(
            "/gcc/array:208:1: runtime error: libstdc++ assertion 'n' failed in f()\n"
            "    #0 0x7f01 in <null> (/s/libpkg.so+0x20)\n"
        )
        return job.Ended(0, "", 1)

    def look_up(texts, env):
        assert env["R"] == "ana.1" and "CSDEBUG_CANARY" not in env  # the stack's own: addr2line runs unwatched
        line = f"in Mine::process_event(Node*) {tmp_path}/compiled/pkg/A.cc:7"
        return [t.replace("in <null> (/s/libpkg.so+0x20)", line) for t in texts], ["no line numbers for libx.so: why"]

    monkeypatch.setattr(job, "guarded", fake)
    monkeypatch.setattr(job, "named", look_up)
    assert job.run_job(spec) == 0
    got = _result(tmp_path)
    assert [(f["file"], f["line"]) for f in got["findings"]] == [("pkg/A.cc", 7)]
    assert got["rows"][0]["modules"] == ["Mine"]
    assert got["reason"].endswith("; no line numbers for libx.so: why")
    assert "<null>" in (tmp_path / "out" / "ubsan.assert").read_text()  # the log itself stays as written


@pytest.mark.parametrize("broken", ["build.json", "stack"])
def test_trouble_before_the_run_is_a_result(tmp_path, monkeypatch, broken):
    spec = _spec(tmp_path)
    _stack(monkeypatch, tmp_path)
    if broken == "build.json":
        (tmp_path / "snap" / "build.json").write_text("{")
    else:

        def no_stack(release):
            raise RuntimeError("no stack")

        monkeypatch.setattr(job.stack, "stack_env", no_stack)
    monkeypatch.setattr(job, "guarded", lambda *args: pytest.fail("ran anyway"))
    assert job.run_job(spec) == 0
    got = _result(tmp_path)
    assert got["status"] == "failed" and got["reason"]


def test_start_errors_are_the_reason(tmp_path, monkeypatch):
    spec = _spec(tmp_path)
    _stack(monkeypatch, tmp_path)

    def fake(command, cwd, env, log, seconds, memory_mib):
        log.write_text("Processing\nCSDEBUG_ERROR cannot load CSDEBUG_CANARY /x\n")
        return job.Ended(3, "", 1)

    monkeypatch.setattr(job, "guarded", fake)
    job.run_job(spec)
    assert "cannot load CSDEBUG_CANARY" in _result(tmp_path)["reason"]


def test_unwritable_result_is_one_line(tmp_path, monkeypatch, capsys):
    spec = replace(_spec(tmp_path), out=str(tmp_path / "file" / "out"))
    (tmp_path / "file").write_text("")
    _stack(monkeypatch, tmp_path)
    assert job.run_job(spec) == 1
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "file" in err


def test_job_reads_the_spec(tmp_path, monkeypatch):
    spec = _spec(tmp_path)
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(asdict(spec)))
    seen = []

    def fake(got):
        seen.append(got)
        (Path(got.out) / "result.json").write_text("{}")
        return 0

    monkeypatch.setattr(job, "run_job", fake)
    assert full.main(["job", str(path)]) == 0
    assert seen == [spec]


@pytest.mark.parametrize("text", [None, "{", "[]", '{"name": "x"}'])
def test_unreadable_spec_is_one_line(tmp_path, capsys, text):
    path = tmp_path / "spec.json"
    if text is not None:
        path.write_text(text)
    good = tmp_path / "good.json"
    good.write_text(json.dumps(asdict(_spec(tmp_path))))
    assert full.main(["job", str(good), str(path)]) == 2
    assert not (tmp_path / "out").exists()  # nothing ran
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "Traceback" not in err


def _many(tmp_path, monkeypatch, **seconds):
    """Specs by name, their paths, and a run_job that records and writes a result."""
    one = _spec(tmp_path)
    specs = {n: replace(one, name=n, out=str(tmp_path / "results" / n), seconds=s) for n, s in seconds.items()}
    paths = []
    for name, spec in specs.items():
        paths.append(tmp_path / f"{name}.json")
        paths[-1].write_text(json.dumps(asdict(spec)))
    ran = []

    def fake(spec):
        assert (Path(spec.out) / "started").is_file()
        ran.append(spec.name)
        if spec.name.startswith("bad"):
            raise RuntimeError("boom")
        (Path(spec.out) / "result.json").write_text("{}")
        return 0

    monkeypatch.setattr(job, "run_job", fake)
    return specs, paths, ran


def test_run_jobs(tmp_path, monkeypatch):
    specs, paths, ran = _many(tmp_path, monkeypatch, done=10, again=10, bad=10, last=10)
    for name, left in (("done", "result.json"), ("again", "started")):
        out = Path(specs[name].out)
        out.mkdir(parents=True)
        (out / left).write_text("{}")
    assert job.run_jobs(paths) == 1
    assert ran == ["bad", "last", "again"]


def test_run_jobs_budget(tmp_path, monkeypatch):
    _, paths, ran = _many(tmp_path, monkeypatch, first=500, long=101, short=50)
    assert job.run_jobs(paths, budget=100) == 1
    assert ran == ["first", "short"]
    assert job.run_jobs(paths, budget=100) == 0  # the retry: the one left starts, however long
    assert ran == ["first", "short", "long"]


def test_run_job_keeps_the_started_mark(tmp_path, monkeypatch):
    spec = _spec(tmp_path)
    _stack(monkeypatch, tmp_path)
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "started").write_text("")
    monkeypatch.setattr(job, "guarded", lambda *args: job.Ended(1, "", 1))
    job.run_job(spec)
    assert (tmp_path / "out" / "started").is_file()
