"""csdebug/full/cache.py: what is out of date, the builds into one install, the shared lock, the snapshot and
build.json. The stack and the compilers are replaced."""

import json
import os
import shutil
import threading
import time
from pathlib import Path

import pytest

from csdebug import full, stack
from csdebug.full import cache
from csdebug.full.source import Prints
from csdebug.runtime import build, layout


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def _package(name: str, links: tuple[str, ...] = (), includes: tuple[str, ...] = ()) -> dict[str, str]:
    header = f"{name.capitalize()}.h"
    libs = " ".join(f"-l{other}" for other in links)
    return {
        f"{name}/autogen.sh": "",
        f"{name}/Makefile.am": f"lib_LTLIBRARIES = lib{name}.la\npkginclude_HEADERS = {header}\n"
        f"lib{name}_la_LIBADD = {libs}\n",
        f"{name}/{header}": f"int {name};\n",
        f"{name}/{name}.cc": "".join(f"#include <{inc}>\n" for inc in includes),
    }


class Project:
    """F with one run folder, and fake builds that record what they were given."""

    def __init__(self, tmp: Path, *packages: dict[str, str]):
        self.f = tmp / "full"
        self.cache = self.f / "cache"
        self.install = self.cache / "install"
        self.release = tmp / "release"
        self.frozen: dict[str, str] = {}
        for package in packages:
            self.frozen |= package
        self.built: list[str] = []
        self.retry: list[str] = []
        self.failing: set[str] = set()
        self.during = lambda package: None
        self.runs = 0

    def rundir(self) -> Path:
        self.runs += 1
        rundir = self.f / "runs" / f"r{self.runs}"
        _write(rundir / "source", self.frozen)
        run = {"release": "ana.1", "commit": "abc", "dirty": False, "retry": self.retry}
        (rundir / "run.json").write_text(json.dumps(run))
        return rundir

    def run(self, want: int = 0) -> Path:
        self.built.clear()
        rundir = self.rundir()
        assert cache.build_all(rundir) == want
        return self.f / "snapshots" / rundir.name

    def build_package(self, checkout, package, folder, env, jobs, stage=None):
        assert jobs == 2
        assert stage is not None
        self.built.append(package)
        self.during(package)
        if package in self.failing:
            raise build.BuildError(f"{package}: made to fail")
        out = build.staged(stage, folder / "install")
        sources = sorted((checkout / package).iterdir())
        _write(out, {f"lib/lib{package}.so.0": "".join(f.read_text() for f in sources)})
        (out / f"lib/lib{package}.so").symlink_to(f"lib{package}.so.0")
        for name, path in layout.installed_headers(checkout, package).items():
            _write(out / "include", {name: path.read_text()})

    def state(self) -> dict:
        return json.loads((self.cache / "state.json").read_text())["packages"]

    def header(self, package: str) -> Path:
        return self.install / "include" / package / f"{package.capitalize()}.h"


@pytest.fixture
def make(tmp_path, monkeypatch):
    def project(*packages):
        p = Project(tmp_path, *packages)
        monkeypatch.setattr(build, "build_package", p.build_package)
        for name in ("build_canary", "build_assert_handler", "build_watcher"):
            monkeypatch.setattr(build, name, lambda folder, env, n=name: _write(folder, {f"install/lib/{n}": n}))
        monkeypatch.setattr(stack, "stack_env", lambda release: {"OFFLINE_MAIN": str(p.release)})
        return p

    return project


def _chain():
    return _package("base"), _package("user", links=("base",), includes=("base/Base.h",)), _package("far")


def test_needs(tmp_path):
    _write(tmp_path, _package("base", links=("base",)) | _package("user", links=("base", "elsewhere")))
    _write(tmp_path, {"base/Makefile.am": "lib_LTLIBRARIES = libbase.la\nLIBADD = \\\n  -lbase\n# -luser\n"})
    assert cache.needs(tmp_path, ["base", "user"]) == {"base": set(), "user": {"base"}}


def test_loop_is_named():
    assert cache.in_order({"a": set(), "b": {"a"}}) == ["a", "b"]
    with pytest.raises(ValueError, match="x.*y|y.*x"):
        cache.in_order({"a": set(), "x": {"y"}, "y": {"x"}})


def test_out_of_date_and_planned():
    prints = {p: Prints("o", "s") for p in ("a", "b", "c")}
    entry = cache.Entry("built", Prints("o", "s"), {}, [], "", 1)
    state = {"a": entry}
    assert not cache.out_of_date("a", state, prints, {})
    assert cache.out_of_date("b", state, prints, {})
    assert cache.out_of_date("a", state, prints, {"c": False})
    assert cache.out_of_date("a", state, {"a": Prints("o", "other")}, {})
    # b failed last time; c was built against the release's b, and b is now planned: assumed to build
    state = {
        "b": cache.Entry("failed", Prints("o", "old"), {}, [], "no", 1),
        "c": cache.Entry("built", Prints("o", "s"), {"b": False}, [], "", 1),
    }
    graph = {"a": set(), "b": set(), "c": {"b"}}
    assert cache.planned(["a", "b", "c"], graph, state, prints) == ["a", "b", "c"]
    state["b"] = cache.Entry("failed", Prints("o", "s"), {}, [], "no", 1)
    assert cache.planned(["a", "b", "c"], graph, state, prints) == ["a"]


def test_nothing_changed_builds_nothing(make, capsys):
    p = make(*_chain())
    p.run()
    assert sorted(p.built) == ["base", "far", "user"]
    assert p.built.index("base") < p.built.index("user")
    assert "3 of 3" in capsys.readouterr().out
    snap = p.run()
    assert p.built == []
    told = json.loads((snap / "build.json").read_text())
    assert (told["release"], told["commit"], told["dirty"], told["mixed"]) == ("ana.1", "abc", False, {})
    assert set(told["packages"]) == {"base", "far", "user"}
    assert told["packages"]["base"].keys() == {"state", "problem", "own", "sources"}
    assert told["packages"]["base"]["state"] == "built"
    assert (snap / "install/lib/libbase.so").is_symlink()
    assert (snap / "install/lib/build_watcher").is_file()
    assert p.state()["user"]["links"] == {"base": True}
    assert not list((p.cache / "stage").iterdir())


def test_cc_edit_builds_one_package(make):
    p = make(*_chain())
    p.run()
    p.frozen["base/base.cc"] = "int edited;\n"
    p.run()
    assert p.built == ["base"]


def test_header_edit_builds_its_users(make):
    p = make(*_chain())
    p.run()
    p.frozen["base/Base.h"] = "int edited;\n"
    p.run()
    assert p.built == ["base", "user"]
    assert p.header("base").read_text() == "int edited;\n"


def test_skipped_package(make, monkeypatch):
    # its library is another package's: it isn't built, its reason is told, and its file isn't its parent's
    p = make(_package("base"), _package("twin"))
    p.frozen["twin/Makefile.am"] = p.frozen["base/Makefile.am"]
    monkeypatch.setattr(cache, "SKIPPED", {"twin": "installs what base does"})
    told = json.loads((p.run() / "build.json").read_text())["packages"]
    assert p.built == ["base"]
    assert (told["base"]["state"], told["twin"]["state"]) == ("built", "failed")
    assert told["twin"]["problem"] == "installs what base does" and told["twin"]["own"]
    p.frozen["twin/twin.cc"] = "int edited;\n"
    p.run()
    assert p.built == []


def test_same_library_twice_stops_the_build(make, capsys):
    p = make(_package("base"), _package("twin"))
    p.frozen["twin/Makefile.am"] = p.frozen["base/Makefile.am"]
    p.run(want=1)
    assert "base and twin both install libbase" in capsys.readouterr().err
    assert p.built == [] and not p.install.exists()


def test_command(make):
    p = make(_package("base"))
    assert full.main(["build", str(p.rundir())]) == 0
    assert (p.f / "snapshots/r1/build.json").is_file()


def test_failed_package(make):
    p = make(*_chain())
    p.run()
    p.frozen["base/base.cc"] = "int broken;\n"
    p.failing = {"base"}
    snap = p.run()
    state = p.state()
    assert state["base"]["state"] == "failed" and "made to fail" in state["base"]["problem"]
    assert state["base"]["files"] == []
    assert state["user"]["links"] == {"base": False}
    assert not (p.install / "include/base").exists()
    assert not (p.install / "lib/libbase.so").is_symlink()
    assert json.loads((snap / "build.json").read_text())["packages"]["base"]["state"] == "failed"
    p.run()
    assert p.built == []
    p.failing = set()
    p.frozen["base/base.cc"] = "int mended;\n"
    p.run()
    assert p.built == ["base", "user"]
    assert p.state()["user"]["links"] == {"base": True}


def test_picked_up_package_keeps_its_headers(make, monkeypatch):
    p = make(*_chain())
    p.run()
    real = cache.remove

    def remove(install, files):
        real(install, files)
        assert p.header("user").is_file()

    def during(package):
        if package == "user":
            assert p.header("user").is_file()
            assert p.state()["user"]["state"] == "unfinished"

    monkeypatch.setattr(cache, "remove", remove)
    p.during = during
    p.frozen["base/base.cc"] = "int broken;\n"
    p.failing = {"base"}
    p.run()
    assert p.built == ["base", "user"]


def test_unfinished_is_rebuilt(make, monkeypatch):
    p = make(*_chain())
    p.run()
    state = json.loads((p.cache / "state.json").read_text())
    state["packages"]["far"]["state"] = "unfinished"
    (p.cache / "state.json").write_text(json.dumps(state))
    real, seen = cache.remove, []

    def remove(install, files):
        if "include/far/Far.h" in files:
            seen.append(p.state()["far"]["state"])
        real(install, files)

    monkeypatch.setattr(cache, "remove", remove)
    p.run()
    assert p.built == ["far"]
    assert seen[0] == "unfinished"
    seen.clear()
    p.frozen["far/far.cc"] = "int edited;\n"
    p.run()
    assert seen[0] == "unfinished"


def test_headers_before_builds(make):
    p = make(_package("one", includes=("two/Two.h",)), _package("two", includes=("one/One.h",)))
    p.run()
    seen = {}
    p.during = lambda package: seen.update({package: p.header({"one": "two", "two": "one"}[package]).read_text()})
    p.frozen |= {"one/One.h": "int new_one;\n", "two/Two.h": "int new_two;\n"}
    p.run()
    assert seen == {"one": "int new_two;\n", "two": "int new_one;\n"}


def test_snapshot_survives_a_rebuild(make):
    p = make(_package("base"), _package("far"))
    snap = p.run()
    lib, header = "lib/libbase.so.0", "include/far/Far.h"
    before = (snap / "install" / lib).read_bytes()
    p.frozen["base/base.cc"] = "int edited;\n"
    later = p.run()
    assert (snap / "install" / lib).read_bytes() == before
    assert (later / "install" / lib).read_bytes() != before
    assert (snap / "install" / header).stat().st_ino == (later / "install" / header).stat().st_ino


def test_snapshot(tmp_path):
    _write(tmp_path, {"install/lib/a.so.0": "a", "there/x": "", "new.part/left": ""})
    (tmp_path / "install/lib/a.so").symlink_to("a.so.0")
    cache.snapshot(tmp_path / "install", tmp_path / "new")
    assert os.readlink(tmp_path / "new/lib/a.so") == "a.so.0"
    assert (tmp_path / "new/lib/a.so.0").stat().st_ino == (tmp_path / "install/lib/a.so.0").stat().st_ino
    assert not (tmp_path / "new/left").exists() and not (tmp_path / "new.part").exists()
    with pytest.raises(FileExistsError):
        cache.snapshot(tmp_path / "install", tmp_path / "there")


def test_place_and_remove(tmp_path):
    install, staged = tmp_path / "install", tmp_path / "staged"
    _write(install, {"include/a/same.h": "same", "include/a/changed.h": "old", "include/a/mode.h": "m"})
    _write(staged, {"include/a/same.h": "same", "include/a/changed.h": "new", "include/a/mode.h": "m", "lib/l.0": "l"})
    (staged / "include/a/mode.h").chmod(0o755)
    (staged / "lib/l").symlink_to("l.0")
    os.link(install / "include/a/changed.h", tmp_path / "snapshot.h")
    inode = {name: (install / name).stat().st_ino for name in ("include/a/same.h", "include/a/changed.h")}
    files = cache.place(staged, install)
    assert sorted(files) == ["include/a/changed.h", "include/a/mode.h", "include/a/same.h", "lib/l", "lib/l.0"]
    assert (install / "include/a/same.h").stat().st_ino == inode["include/a/same.h"]
    assert (install / "include/a/changed.h").stat().st_ino != inode["include/a/changed.h"]
    assert (tmp_path / "snapshot.h").read_text() == "old"
    assert os.access(install / "include/a/mode.h", os.X_OK)
    assert os.readlink(install / "lib/l") == "l.0"
    cache.remove(install, [*files, "never/there"])
    assert install.is_dir() and not list(install.iterdir())


def test_removed_header_leaves_the_install(make):
    p = make(_package("base"))
    p.frozen |= {"base/Makefile.am": "pkginclude_HEADERS = Base.h Old.h\n", "base/Old.h": "int old;\n"}
    p.run()
    assert (p.install / "include/base/Old.h").is_file()
    p.frozen["base/Makefile.am"] = "pkginclude_HEADERS = Base.h\n"
    del p.frozen["base/Old.h"]
    p.run()
    assert not (p.install / "include/base/Old.h").exists()


def test_removed_package(make):
    p = make(_package("base"), _package("far"))
    p.run()
    for name in [n for n in p.frozen if n.startswith("far/")]:
        del p.frozen[name]
    p.run()
    assert p.built == []
    assert set(p.state()) == {"base"}
    assert not (p.install / "include/far").exists() and not (p.install / "lib/libfar.so.0").exists()


def test_new_release_or_no_install_starts_over(make):
    p = make(_package("base"))
    p.run()
    shutil.rmtree(p.install)
    p.run()
    assert p.built == ["base"]
    state = json.loads((p.cache / "state.json").read_text())
    (p.cache / "state.json").write_text(json.dumps(state | {"release": "ana.0"}))
    _write(p.install, {"left/over": ""})
    p.run()
    assert p.built == ["base"] and not (p.install / "left").exists()


def test_mixed(make):
    base = _package("base") | {
        "base/Makefile.am": "lib_LTLIBRARIES = libbase.la\npkginclude_HEADERS = Base.h Same.h\n",
        "base/Same.h": "int same;\n",
    }
    mid = _package("mid") | {"mid/Mid.h": "#include <base/Base.h>\n#include <base/Same.h>\n"}
    p = make(base, mid, _package("top", includes=("mid/Mid.h",)))
    _write(p.release, {"include/base/Base.h": "int theirs;\n", "include/base/Same.h": "int same;\n"})
    p.failing = {"base"}
    snap = p.run()
    mixed = json.loads((snap / "build.json").read_text())["mixed"]
    assert mixed == {"mid": ["base/Base.h"], "top": ["base/Base.h"]}


def test_other_error_stops_the_job(make, capsys):
    p = make(*_chain())

    def during(package):
        if package == "base":
            raise OSError("disk full\nsecond line")

    p.during = during
    snap = p.run(want=1)
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "base" in err and "disk full" in err
    assert "user" not in p.built
    assert p.state()["base"]["state"] == p.state()["user"]["state"] == "unfinished"
    assert not snap.exists()
    assert not (p.cache / "lock").exists()


def test_loop_stops_the_command(make, capsys):
    p = make(_package("one", links=("two",)), _package("two", links=("one",)))
    p.run(want=1)
    assert "one" in capsys.readouterr().err


BEAT = {"beat": 0.05, "dead": 0.6}


def _dead_lock(path: Path) -> None:
    path.write_text("elsewhere 1 - deadtoken\n")


def _hold(path: Path, log: list[str], name: str) -> None:
    with cache.shared_lock(path, **BEAT) as check:
        log.append(f"in {name}")
        time.sleep(0.2)
        check()
        log.append(f"out {name}")


def test_lock_second_holder_waits(tmp_path, capsys):
    path, log = tmp_path / "lock", []
    with cache.shared_lock(path, **BEAT):
        other = threading.Thread(target=_hold, args=(path, log, "b"))
        other.start()
        time.sleep(0.9)  # past dead: the heartbeat keeps the lock ours
        assert log == []
        assert str(os.getpid()) in path.read_text()
    other.join(5)
    assert log == ["in b", "out b"]
    assert capsys.readouterr().out.count("waiting") == 1
    assert list(tmp_path.iterdir()) == []


def test_lock_wait_ends(tmp_path):
    path = tmp_path / "lock"
    with cache.shared_lock(path, **BEAT), pytest.raises(RuntimeError, match=str(os.getpid())):
        with cache.shared_lock(path, wait=0.1, **BEAT):
            pass


def test_dead_lock_is_taken_over_once(tmp_path):
    path, log = tmp_path / "lock", []
    _dead_lock(path)
    threads = [threading.Thread(target=_hold, args=(path, log, name)) for name in "ab"]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert [entry.split()[0] for entry in log] == ["in", "out", "in", "out"]
    assert list(tmp_path.iterdir()) == []


def test_slow_waiter_leaves_the_new_holder(tmp_path):
    path = tmp_path / "lock"
    _dead_lock(path)
    seen = cache._look(path)
    assert seen is not None
    mine = tmp_path / "slow.new"
    mine.write_text("slow 2 - slowtoken\n")
    with cache.shared_lock(path, beat=0.05, dead=0.2):
        holder = path.read_text()
        assert cache._take_over(path, seen, mine) is False
        assert path.read_text() == holder
    assert list(tmp_path.iterdir()) == [mine]


def test_old_holder_after_a_take_over(tmp_path):
    path = tmp_path / "lock"
    with cache.shared_lock(path, **BEAT) as check:
        check()
        (tmp_path / "other").write_text("elsewhere 1 - newtoken\n")
        (tmp_path / "other").replace(path)
        with pytest.raises(RuntimeError, match="lock"):
            check()
    assert path.read_text() == "elsewhere 1 - newtoken\n"


def test_retry_builds_a_failed_package_again(make):
    p = make(*_chain())
    p.failing = {"base"}
    p.run()
    p.failing = set()
    p.run()
    assert p.built == []
    p.retry = ["base", "far"]  # far was built: nothing to retry
    p.run()
    assert p.built == ["base", "user"] and p.state()["base"]["state"] == "built"


def test_read_state(make):
    p = make(_package("base"))
    assert cache.read_state(p.cache, "ana.1") is None
    p.run()
    assert (cache.read_state(p.cache, "ana.1") or {})["base"].state == "built"
    assert cache.read_state(p.cache, "ana.2") is None
    assert cache.saved_state(p.cache)["release"] == "ana.1"
