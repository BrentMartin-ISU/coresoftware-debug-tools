"""csdebug/full/submit.py: what to run, the job groups, the DAG and submit files, and `full run`. The stack, condor,
the catalog and the macros clone are replaced."""

import json
import shutil
import subprocess
from dataclasses import asdict
from pathlib import Path

import pytest

from csdebug import compile_commands, full, settings, stack
from csdebug.full import cache, inputs, job, source, submit
from csdebug.runtime import setup

COMMIT = "a" * 40


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def _history(**macros):
    return {name: {"ran": list(ran), "loaded": list(loaded), "seconds": 1} for name, (ran, loaded) in macros.items()}


def test_cover():
    ran = {"b": {"x", "y"}, "a": {"x", "y"}, "c": {"z"}, "d": {"x"}}
    assert submit.cover({"x", "y", "z", "nobody"}, ran) == ["a", "c"]
    assert submit.cover(set(), ran) == []


def test_choose():
    history = _history(
        m1=(["mod"], ["mod", "lib"]),
        m2=(["mod"], ["mod"]),
        main=([], ["lib"]),
        big=(["h1", "h2"], []),
        small=(["h1"], []),
        other=([], ["lib"]),
    )
    modules = {"mod", "h1", "h2", "lonely"}
    rebuilt = {"mod", "lib", "h1", "h2", "lonely"}
    got = submit.choose({"mod", "lib"}, rebuilt, modules, history, {"main"})
    assert got.macros == ["big", "m1", "m2", "main"]
    assert got.not_run == ["other", "small"]
    assert got.unreached == ["lonely"]


def test_shared_header_edit():
    history = _history(main=([], ["trackbase"]), M=(["tpc"], ["trackbase", "tpc"]))
    got = submit.choose({"trackbase"}, {"trackbase", "tpc"}, {"tpc"}, history, {"main"})
    assert got == submit.Choice(["M", "main"], [], [])


def _spec(name: str, memory: int = 8192, seconds: int = 7200) -> job.JobSpec:
    return job.JobSpec(name, "/m.C", "/m", "", 5, {}, "/s", "/src", "/p", f"/r/{name}", seconds, memory)


def test_groups():
    names = lambda jobs: sorted(s.name for one in jobs for s in one)  # noqa: E731
    specs = [_spec(f"s{i:02d}") for i in range(22)]
    jobs = submit.groups(specs, {})
    assert len(jobs) == 6 and max(map(len, jobs)) == 4 and names(jobs) == names([specs])
    specs = [_spec(f"s{i:02d}") for i in range(30)]
    assert len(submit.groups(specs, {s.name: 110.0 for s in specs})) == 1
    jobs = submit.groups(specs, {s.name: 110.0 for s in specs} | {"s07": 5000.0})
    assert ["s07"] in [[s.name for s in one] for one in jobs] and names(jobs) == names([specs])
    specs = [_spec(f"s{i}", 16384 if i % 2 else 4096) for i in range(16)]
    jobs = submit.groups(specs, {})
    assert len(jobs) == 4 and all(len({s.memory_mib for s in one}) == 1 for one in jobs)


RUNDIR, TMP = Path("/f/runs/R"), Path("/tmp/csdebug-full-R")  # noqa: S108


def test_dag():
    text = submit.dag(["macros-01", "macros-02"], True, "/usr/bin/env report R", RUNDIR, TMP)
    assert text.splitlines() == [
        f"CONFIG {TMP}/dagman.config",
        f"JOB build {RUNDIR}/build.sub",
        f"JOB macros-01 {RUNDIR}/macros-01.sub",
        f"JOB macros-02 {RUNDIR}/macros-02.sub",
        "PARENT build CHILD macros-01 macros-02",
        "RETRY macros-01 1",
        "RETRY macros-02 1",
        f"FINAL report {RUNDIR}/macros-02.sub NOOP",
        "SCRIPT POST report /usr/bin/env report R",
    ]
    text = submit.dag(["macros-01"], False, "cmd", RUNDIR, TMP)
    assert "build" not in text and "PARENT" not in text and "RETRY macros-01 1\n" in text


def _sub(text: str) -> dict[str, str]:
    assert text.endswith("queue 1\n")
    return dict(line.split(" = ", 1) for line in text.splitlines() if " = " in line)


def test_submit_files():
    env = {"HOME": "/h", "USER": "u", "LD_LIBRARY_PATH": "/a:/b", "PYTHONPATH": "/p", "PATH": "/bin"}
    jobs = {"macros-01": [_spec("a", 4096), _spec("b", 8192)], "macros-02": [_spec("c", seconds=40000)]}
    files = submit.submit_files(RUNDIR, "/c/.venv/bin/python", env, jobs, True, TMP)
    assert sorted(files) == ["build.sub", "macros-01.sub", "macros-02.sub"]
    for name, text in files.items():
        one = _sub(text)
        stem = name.removesuffix(".sub")
        assert (one["universe"], one["getenv"], one["should_transfer_files"]) == ("vanilla", "False", "NO")
        assert one["environment"] == '"HOME=/h USER=u LD_LIBRARY_PATH=/a:/b"'
        assert one["executable"] == "/c/.venv/bin/python" and one["initialdir"] == str(settings.ROOT)
        assert one["log"] == f"{TMP}/{stem}.log"
        assert (one["output"], one["error"]) == (f"{RUNDIR}/{stem}.out", f"{RUNDIR}/{stem}.err")
    build = _sub(files["build.sub"])
    assert build["arguments"] == f'"-m csdebug full build {RUNDIR}"'
    assert (build["request_cpus"], build["request_memory"], build["allowed_job_duration"]) == ("4", "12288", "21600")
    one, two = _sub(files["macros-01.sub"]), _sub(files["macros-02.sub"])
    assert one["arguments"] == f'"-m csdebug full job {RUNDIR}/jobs/a.json {RUNDIR}/jobs/b.json"'
    assert (one["request_cpus"], one["request_memory"]) == ("1", "8704")
    assert (one["allowed_job_duration"], two["allowed_job_duration"]) == (str(8 * 3600 + 1800), "41800")
    assert "build.sub" not in submit.submit_files(RUNDIR, "py", env, jobs, False, TMP)


MACRO = "void {}(int nEvents = 1)\n{{\n  Fun4AllServer::instance();\n}}\n"


class Clone:
    """This clone with a table and a macros copy, a checkout with two packages, and a record of what was called."""

    def __init__(self, tmp: Path):
        self.root = tmp / "clone"
        self.co = tmp / "co"
        self.tmp = tmp / "tmpdir"
        self.tmp.mkdir()
        self.table = self.root / "macros.toml"
        self.f = self.root / "out" / compile_commands.out_dir(self.co).name / "full"
        self.macros = self.root / "out" / "macros" / COMMIT
        self.calls: list[list[str]] = []
        self.built: list[Path] = []
        self.nice: list[int] = []
        files = {".clang-tidy": "", "base/autogen.sh": "", "base/Makefile.am": "lib_LTLIBRARIES = libbase.la\n"}
        files |= {"base/Base.h": "class Base : public SubsysReco {};\n", "lib/autogen.sh": ""}
        files |= {"lib/Makefile.am": "lib_LTLIBRARIES = liblib.la\nliblib_la_LIBADD = -lbase\n"}
        _write(self.co, files)
        for args in (["init", "-q"], ["add", "."]):
            subprocess.run(["git", "-C", str(self.co), *args], check=True, capture_output=True, timeout=30)
        who = ["-c", "user.name=T", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
        command = ["git", "-C", str(self.co), *who, "commit", "-qm", "x"]
        subprocess.run(command, check=True, capture_output=True, timeout=30)
        self.entries([f"M{i:02d}" for i in range(22)])

    def entries(self, names: list[str], extra: str = "") -> None:
        text = f'commit = "{COMMIT}"\n[runs.r]\nnumber = 1\ntags = {{ DST_X = "t" }}\n'
        for name in names:
            _write(self.macros, {f"d/{name}.C": MACRO.format(name)})
            text += f'[[macro]]\npath = "d/{name}.C"\nargs = {{ nEvents = "{{events}}" }}\n'
        _write(self.root, {"macros.toml": text + extra})

    def state(self) -> None:
        """As if everything had been built."""
        files = source.listed(self.co)
        prints = source.fingerprints(self.co, files, ["base", "lib"], "ana.1")
        links = {"base": {}, "lib": {"base": True}}
        entries = {p: asdict(cache.Entry("built", prints[p], links[p], [], "", 1)) for p in links}
        (self.f / "cache" / "install").mkdir(parents=True)
        (self.f / "cache" / "state.json").write_text(json.dumps({"release": "ana.1", "packages": entries}))

    def run(self, *args: str) -> int:
        return full.main(["run", *args])

    def rundir(self) -> Path:
        (one,) = (self.f / "runs").iterdir()
        return one

    def told(self) -> dict:
        return json.loads((self.rundir() / "run.json").read_text())


@pytest.fixture
def clone(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    c = Clone(tmp_path)
    monkeypatch.setattr(settings, "ROOT", c.root)
    monkeypatch.setattr(submit, "TABLE", c.table)
    monkeypatch.setattr(submit, "TMP", c.tmp)
    monkeypatch.setattr(submit, "_call", lambda command, cwd=None: c.calls.append(command))
    monkeypatch.setattr(setup, "setup_problems", lambda *a: [])
    monkeypatch.setattr(stack, "release", lambda: "ana.1")
    monkeypatch.setattr(stack, "stack_env", lambda release: {})
    monkeypatch.setattr(cache, "build_all", lambda rundir: c.built.append(rundir) or 0)
    monkeypatch.setattr(submit.os, "nice", c.nice.append)
    monkeypatch.chdir(c.co)
    return c


def test_run_submits(clone, monkeypatch, capsys):
    monkeypatch.setenv("LD_LIBRARY_PATH", "/a")
    assert clone.run() == 0
    rundir, out = clone.rundir(), capsys.readouterr().out
    tmp = clone.tmp / f"csdebug-full-{rundir.name}"
    assert tmp.stat().st_mode & 0o777 == 0o700
    assert (tmp / "dagman.config").read_text() == "DAGMAN_USE_STRICT = 0\n"
    python = clone.root / ".venv/bin/python"
    command = f"/usr/bin/env LD_LIBRARY_PATH=/a {python} -m csdebug full report --final {rundir}"
    assert (tmp / "run.dag").read_text().endswith(f"SCRIPT POST report {command}\n")
    assert clone.calls == [["condor_submit_dag", "-maxjobs", "10", str(tmp / "run.dag")]]
    assert clone.built == []
    assert rundir.name in out and str(tmp) in out
    assert out.index("condor: 1 build job, 6 macro jobs") < out.index(str(tmp))
    told = clone.told()
    assert (told["id"], told["whole"], told["release"], told["macros_commit"]) == (rundir.name, True, "ana.1", COMMIT)
    assert told["dirty"] is False and len(told["commit"]) == 40
    assert (told["retry"], told["not_run"], told["unreached"], told["not_submitted"]) == ([], [], [], {})
    assert len(told["submitted"]) == 22 and "d__M00" in told["submitted"]
    spec = job.JobSpec(**json.loads((rundir / "jobs/d__M00.json").read_text()))
    assert spec == job.JobSpec(
        name="d__M00",
        macro=str(clone.macros / "d/M00.C"),
        macros=str(clone.macros),
        arguments="5",
        events=5,
        lists={},
        snapshot=str(clone.f / "snapshots" / rundir.name),
        source=str(rundir / "source"),
        prefix=str(clone.f / "cache/source"),
        out=str(rundir / "results/d__M00"),
        seconds=7200,
        memory_mib=8192,
    )
    assert told["inputs"] == {name: None for name in told["submitted"]}
    assert (rundir / "source/base/Base.h").is_file()
    assert (rundir / "macros-06.sub").is_file() and (rundir / "build.sub").is_file()


def test_dry_run_submits_nothing(clone, capsys):
    assert clone.run("--dry-run") == 0
    out = capsys.readouterr().out
    assert "base" in out and "lib" in out and "d/M21.C" in out
    assert "condor: 1 build job, 6 macro jobs" in out
    assert clone.calls == [] and clone.built == []
    assert not clone.f.exists() and not list(clone.tmp.iterdir())


def test_nothing_to_build(clone, capsys):
    clone.state()
    assert clone.run() == 0
    assert clone.built == [clone.rundir()]
    assert "condor: no build job, 6 macro jobs" in capsys.readouterr().out
    assert "JOB build" not in (clone.tmp / f"csdebug-full-{clone.rundir().name}" / "run.dag").read_text()
    assert not (clone.rundir() / "build.sub").exists()


def test_build_seconds():
    entry = lambda seconds: cache.Entry("built", source.Prints("", ""), {}, [], "", seconds)  # noqa: E731
    state = {"a": entry(400), "b": entry(100), "c": entry(100), "unfinished": entry(0)}
    assert submit.build_seconds([], state) == 0
    assert submit.build_seconds(["a", "b"], state) == 400
    assert submit.build_seconds(["a", "b", "c", "unfinished", "new"], state) == 420


@pytest.fixture
def ran(clone, monkeypatch):
    """The names of the specs run on the node; each gets a result, except those named No*."""
    names = []

    def fake(paths):
        assert clone.built == [clone.rundir()] and clone.nice == [19]
        built = {"packages": {}}  # what the replaced build_all would have left
        _write(clone.f, {f"snapshots/{clone.rundir().name}/build.json": json.dumps(built)})
        for path in paths:
            spec = job.JobSpec(**json.loads(path.read_text()))
            names.append(spec.name)
            if "No" not in spec.name:
                _write(Path(spec.out), {"result.json": "{}"})
        return int(any("No" in name for name in names))

    monkeypatch.setattr(submit, "run_jobs", fake)
    return names


def test_here(clone, ran, capsys):
    assert clone.run("--here", "--macro", "d/M01.C", "--macro", "d/M02.C") == 0
    out = capsys.readouterr().out
    assert ran == ["d__M01", "d__M02"]
    assert clone.calls == [] and not list(clone.tmp.iterdir())
    assert "on this node, nothing on condor; expected: build 2 min, macros 30 min in all" in out
    assert "2 of 2 macros have a result" in out and "macro job" not in out
    assert not list(clone.rundir().glob("*.sub"))
    assert (clone.rundir() / "ended").is_file() and (clone.rundir() / "report.md").is_file()
    assert str(clone.rundir() / "report.md") in out


def test_here_without_a_result(clone, ran, capsys):
    clone.entries(["NoResult", "Good"])
    assert clone.run("--here", "--macro", "d/NoResult.C", "--macro", "d/Good.C") == 1
    assert "1 of 2 macros have a result" in capsys.readouterr().out
    assert "lost: no result" in (clone.rundir() / "report.md").read_text()


def test_here_too_long(clone, ran, capsys):
    for extra in ([], ["--dry-run"]):
        assert clone.run("--here", *extra) == 2
        out, err = capsys.readouterr()
        assert "macros 330 min" in out and "condor" in err and err.count("\n") == 1
    assert ran == [] and clone.built == [] and not list((clone.f / "runs").iterdir())


def test_here_dry_run(clone, ran, capsys):
    assert clone.run("--here", "--dry-run", "--macro", "d/M01.C") == 0
    assert "macros 15 min" in capsys.readouterr().out
    assert ran == [] and clone.built == [] and not clone.f.exists()


def test_here_while_another_builds(clone, ran, capsys):
    clone.state()
    (clone.f / "cache" / "lock").write_text("x")
    assert clone.run("--here", "--macro", "d/M01.C") == 2
    assert "another build" in capsys.readouterr().err and ran == [] and clone.built == []


def test_here_failed_build(clone, ran, monkeypatch, capsys):
    monkeypatch.setattr(cache, "build_all", lambda rundir: 1)
    assert clone.run("--here", "--macro", "d/M01.C") == 2
    assert str(clone.rundir()) in capsys.readouterr().err and ran == []
    assert "the build failed" in (clone.rundir() / "report.md").read_text()


def test_a_held_lock_needs_the_build_job(clone, capsys):
    clone.state()
    (clone.f / "cache" / "lock").write_text("x")
    assert clone.run("--dry-run") == 0
    assert "condor: 1 build job" in capsys.readouterr().out


def test_not_submitted(clone, monkeypatch):
    entries = '[[macro]]\npath = "d/Skip.C"\nskip = "not wanted"\n'
    entries += '[[macro]]\npath = "d/Writes.C"\nargs = { nEvents = "{events}" }\n'
    entries += '[[macro]]\npath = "d/NoFile.C"\ninput = "r"\nargs = { nEvents = "{events}" }\n'
    entries += 'lists = { "in.list" = "DST_X" }\n'
    shutil.rmtree(clone.macros)
    clone.entries(["Good"], entries)
    _write(clone.macros, {f"d/{n}.C": MACRO.format(n) for n in ("Skip", "NoFile", "Unlisted")})
    _write(clone.macros, {"d/Writes.C": 'void Writes(int nEvents) { system("x"); Fun4AllServer::instance(); }\n'})
    gone = [str(clone.root / "gone1"), str(clone.root / "gone2")]
    monkeypatch.setattr(inputs, "_catalog", lambda run, wanted, tag, env: gone)
    assert clone.run() == 0
    told = clone.told()
    assert told["submitted"] == ["d__Good"]
    got = told["not_submitted"]
    assert {path: one["status"] for path, one in got.items()} == {
        "d/NoFile.C": "no input",
        "d/Skip.C": "skipped",
        "d/Unlisted.C": "not set up",
        "d/Writes.C": "skipped",
    }
    assert got["d/Skip.C"]["reason"] == "not wanted" and "system" in got["d/Writes.C"]["reason"]
    assert gone[0] in got["d/NoFile.C"]["reason"] and "2 of 2" in got["d/NoFile.C"]["reason"]
    assert json.loads((clone.f / "inputs.json").read_text()) == {"1 DST_X t": gone}
    assert told["inputs"] == {"d__Good": None}


def test_run_numbers(clone):
    """The report words a macro's events with its input run's number."""
    entries = '[[macro]]\npath = "d/Data.C"\ninput = "r"\nargs = { nEvents = "{events}" }\n'
    clone.entries(["Sim"], entries)
    _write(clone.macros, {"d/Data.C": MACRO.format("Data")})
    assert clone.run("--macro", "d/Sim.C", "--macro", "d/Data.C") == 0
    assert clone.told()["inputs"] == {"d__Sim": None, "d__Data": 1}


def test_nothing_to_run(clone, capsys):
    clone.entries([], '[[macro]]\npath = "d/M00.C"\nskip = "no"\n')
    shutil.rmtree(clone.macros)
    _write(clone.macros, {"d/M00.C": MACRO.format("M00")})
    assert clone.run() == 2
    assert capsys.readouterr().err.count("\n") == 1
    assert not list((clone.f / "runs").iterdir()) and clone.calls == []


def _last_full(clone, own: str) -> None:
    source_files = source.listed(clone.co)
    prints = source.fingerprints(clone.co, source_files, ["base", "lib"], "ana.1")
    packages = {p: {"own": own if p == "base" else prints[p].own} for p in prints}
    _write(clone.f, {"last-full": "L\n", "snapshots/L/build.json": json.dumps({"packages": packages})})
    history = {"d/M03.C": {"ran": ["base"], "loaded": ["base"], "seconds": 10}}
    history["d/M04.C"] = {"ran": [], "loaded": ["lib"], "seconds": 10}
    _write(clone.f, {"history.json": json.dumps(history)})


@pytest.mark.parametrize("args", [["--changed"], ["--package", "base"]])
def test_changed_without_a_full_run(clone, capsys, args):
    assert clone.run(*args) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "whole set first" in err
    assert not (clone.f / "runs").exists()


def test_changed(clone):
    _last_full(clone, "old")
    assert clone.run("--changed") == 0
    told = clone.told()
    assert told["whole"] is False and told["submitted"] == ["d__M03"]


def test_package(clone, capsys):
    _last_full(clone, "old")
    clone.state()
    path = clone.f / "cache" / "state.json"
    state = json.loads(path.read_text())
    state["packages"]["base"]["state"] = "failed"
    path.write_text(json.dumps(state))
    assert clone.run("--package", "base/") == 0
    assert clone.told()["retry"] == ["base"] and clone.told()["submitted"] == ["d__M03"]
    capsys.readouterr()
    assert clone.run("--package", "nothere", "--dry-run") == 2
    assert capsys.readouterr().err.count("\n") == 1


def test_macro(clone, capsys):
    assert clone.run("--macro", "d/M01.C", "--macro", "d/M02.C") == 0
    told = clone.told()
    assert (told["whole"], told["submitted"]) == (False, ["d__M01", "d__M02"])
    assert (told["not_run"], told["unreached"]) == ([], [])
    capsys.readouterr()
    assert clone.run("--macro", "d/No.C", "--dry-run") == 2
    assert capsys.readouterr().err.count("\n") == 1
    assert clone.run("--macro", "d/M01.C", "--changed") == 2


def test_submit_failure_names_the_run_folder(clone, monkeypatch, capsys):
    def fail(command, cwd=None):
        raise RuntimeError("condor_submit_dag failed: no")

    monkeypatch.setattr(submit, "_call", fail)
    assert clone.run() == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and str(clone.rundir()) in err


def test_setup_problem(clone, monkeypatch, capsys):
    monkeypatch.setattr(setup, "setup_problems", lambda *a: ["not here"])
    assert clone.run() == 2
    assert capsys.readouterr().err == "full run: not here\n"


def test_macros_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ROOT", tmp_path)
    part = tmp_path / "out/macros" / f"{COMMIT}.part"
    _write(part, {"left": "over"})
    calls = []

    def fake(command, cwd=None):
        calls.append(command)
        if command[1] == "clone":
            assert not part.exists()
            part.mkdir()

    monkeypatch.setattr(submit, "_call", fake)
    got = submit.macros_copy(COMMIT)
    assert got == tmp_path / "out/macros" / COMMIT and got.is_dir() and not part.exists()
    assert calls == [
        ["git", "clone", "https://github.com/sPHENIX-Collaboration/macros.git", str(part)],
        ["git", "-C", str(part), "checkout", COMMIT],
    ]
    assert submit.macros_copy(COMMIT) == got and len(calls) == 2


def test_failed_call_is_one_error():
    with pytest.raises(RuntimeError, match="false"):
        submit._call(["false"])
    with pytest.raises(RuntimeError, match="no-such-program"):
        submit._call(["no-such-program"])
