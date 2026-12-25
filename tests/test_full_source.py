"""csdebug/full/source.py: the frozen copy of the checkout, the sync into the compiled copy, and the fingerprints that
say what is out of date."""

import os
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from csdebug.full import source
from csdebug.runtime import build

PACKAGES = ["base", "far", "user"]


def _git(repo: Path, *args: str) -> None:
    who = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(repo), *who, *args], check=True, capture_output=True, timeout=30)


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    root = tmp_path / "co"
    _write(
        root,
        {
            ".gitignore": "*.o\n",
            "base/Makefile.am": "pkginclude_HEADERS = Base.h\n",
            "base/autogen.sh": "#!/bin/sh\n",
            "base/Base.h": "int base;\n",
            "user/Makefile.am": "pkginclude_HEADERS = User.h\n",
            "user/autogen.sh": "#!/bin/sh\n",
            "user/User.h": "int user;\n",
            "user/User.cc": '#include "User.h"\n#include <base/Base.h>\n',
            "far/Makefile.am": "",
            "far/autogen.sh": "#!/bin/sh\n",
            "far/Far.cc": "int far;\n",
        },
    )
    (root / "base/autogen.sh").chmod(0o755)
    _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "start")
    return root


def _prints(root: Path, packages=PACKAGES, release="ana.1"):
    files = sorted(f.relative_to(root).as_posix() for f in root.rglob("*") if not f.is_dir() or f.is_symlink())
    return source.fingerprints(root, [f for f in files if not f.startswith(".git")], packages, release)


def _changed(before, after, which: str) -> set[str]:
    return {p for p in before if getattr(before[p], which) != getattr(after[p], which)}


def test_freeze(repo, tmp_path):
    _write(repo, {"base/Base.h": "int edited;\n", "base/New.h": "int new_;\n", "base/x.o": "ignored"})
    (repo / "far/Far.cc").unlink()
    (repo / "far/link.h").symlink_to("../base/Base.h")
    frozen = tmp_path / "frozen"
    got = source.freeze(repo, frozen)
    assert got["dirty"] is True
    assert len(got["commit"]) == 40
    assert "base/New.h" in got["files"] and "base/x.o" not in got["files"] and "far/Far.cc" not in got["files"]
    assert sorted(got["files"]) == sorted(
        f.relative_to(frozen).as_posix() for f in frozen.rglob("*") if f.is_symlink() or f.is_file()
    )
    assert (frozen / "base/Base.h").read_text() == "int edited;\n"
    assert os.access(frozen / "base/autogen.sh", os.X_OK)
    assert os.readlink(frozen / "far/link.h") == "../base/Base.h"


def test_listed_is_what_freeze_copies(repo, tmp_path):
    _write(repo, {"base/New.h": "int new_;\n", "base/x.o": "ignored"})
    (repo / "far/Far.cc").unlink()
    got = source.listed(repo)
    assert "base/New.h" in got and "base/x.o" not in got and "far/Far.cc" not in got
    assert got == source.freeze(repo, tmp_path / "frozen")["files"]


def test_freeze_clean_checkout(repo, tmp_path):
    assert source.freeze(repo, tmp_path / "frozen")["dirty"] is False


def test_freeze_refuses(repo, tmp_path):
    (tmp_path / "there").mkdir()
    with pytest.raises(FileExistsError):
        source.freeze(repo, tmp_path / "there")
    (tmp_path / "plain").mkdir()
    with pytest.raises(source.SourceError, match="git"):
        source.freeze(tmp_path / "plain", tmp_path / "frozen")
    assert not (tmp_path / "frozen").exists()


def test_sync(repo, tmp_path):
    (repo / "far/link.h").symlink_to("../base/Base.h")
    first = source.freeze(repo, tmp_path / "one")
    compiled = tmp_path / "source"
    source.sync(tmp_path / "one", first["files"], compiled)
    assert os.readlink(compiled / "far/link.h") == "../base/Base.h"
    (compiled / "far/configure").write_text("made by autogen.sh")
    os.utime(compiled / "base/Base.h", (1000, 1000))
    os.utime(compiled / "user/User.h", (1000, 1000))

    (repo / "far/Far.cc").unlink()
    _write(repo, {"user/User.h": "int USER;\n"})  # same size
    (repo / "user/autogen.sh").chmod(0o755)  # mode only
    second = source.freeze(repo, tmp_path / "two")
    os.utime(tmp_path / "two/user/User.h", (1000, 1000))  # the date says unchanged
    source.sync(tmp_path / "two", second["files"], compiled)

    assert (compiled / "base/Base.h").stat().st_mtime == 1000
    assert (compiled / "user/User.h").read_text() == "int USER;\n"
    assert os.access(compiled / "user/autogen.sh", os.X_OK)
    assert not (compiled / "far/Far.cc").exists()
    assert (compiled / "far/configure").exists()
    assert (tmp_path / "source.files").is_file()
    assert not (tmp_path / "source.files.part").exists()


def test_sync_file_and_folder_change_places(tmp_path):
    one, two, compiled = tmp_path / "one", tmp_path / "two", tmp_path / "source"
    _write(one, {"a": "file", "b/x": "in a folder"})
    _write(two, {"a/x": "in a folder", "b": "file"})
    source.sync(one, ["a", "b/x"], compiled)
    source.sync(two, ["a/x", "b"], compiled)
    assert (compiled / "a/x").read_text() == "in a folder"
    assert (compiled / "b").read_text() == "file"


def test_interrupted_sync_keeps_its_list(tmp_path, monkeypatch):
    one, two, compiled = tmp_path / "one", tmp_path / "two", tmp_path / "source"
    _write(one, {"old": "old"})
    _write(two, {"added": "added", "boom": "boom"})
    source.sync(one, ["old"], compiled)
    real = shutil.copyfile

    def copyfile(src, dst, **kwargs):
        if Path(src).name == "boom":
            raise KeyboardInterrupt
        return real(src, dst, **kwargs)

    monkeypatch.setattr(shutil, "copyfile", copyfile)
    with pytest.raises(KeyboardInterrupt):
        source.sync(two, ["added", "boom"], compiled)
    assert (compiled / "added").exists()
    monkeypatch.undo()
    source.sync(one, ["old"], compiled)  # "added" is in neither this list nor the last finished one
    assert sorted(f.name for f in compiled.iterdir()) == ["old"]


def test_find_packages(repo):
    _write(repo, {".hidden/p/Makefile.am": "", ".hidden/p/autogen.sh": "", "half/Makefile.am": ""})
    _write(repo, {"a/b/Makefile.am": "", "a/b/autogen.sh": ""})
    assert source.find_packages(repo) == ["a/b", "base", "far", "user"]


def test_header_edit_reaches_users(repo):
    before = _prints(repo)
    _write(repo, {"base/Base.h": "int edited;\n"})
    after = _prints(repo)
    assert _changed(before, after, "own") == {"base"}
    assert _changed(before, after, "sources") == {"base", "user"}


def test_header_reached_through_another(repo):
    _write(repo, {"deep/Makefile.am": "pkginclude_HEADERS = Deep.h\n", "deep/Deep.h": "int deep;\n"})
    _write(repo, {"base/Base.h": "#include <deep/Deep.h>\n"})
    packages = [*PACKAGES, "deep"]
    before = _prints(repo, packages)
    _write(repo, {"deep/Deep.h": "int edited;\n"})
    after = _prints(repo, packages)
    assert _changed(before, after, "own") == {"deep"}
    assert _changed(before, after, "sources") == {"base", "deep", "user"}


def test_nested_package_is_not_its_parents(repo):
    _write(repo, {"a/Makefile.am": "", "a/A.cc": "", "a/b/Makefile.am": "", "a/b/B.cc": "#include <base/Base.h>\n"})
    packages = [*PACKAGES, "a", "a/b"]
    before = _prints(repo, packages)
    _write(repo, {"a/b/B.cc": "#include <base/Base.h>\nint edited;\n"})
    after = _prints(repo, packages)
    assert _changed(before, after, "own") == _changed(before, after, "sources") == {"a/b"}
    _write(repo, {"base/Base.h": "int edited;\n"})  # reached by the nested package's source, not the parent's
    assert "a" not in _changed(after, _prints(repo, packages), "sources")


def test_symlink_counts_by_its_target(repo):
    (repo / "far/link.h").symlink_to("../base/Base.h")
    before = _prints(repo)
    (repo / "far/link.h").unlink()
    (repo / "far/link.h").symlink_to("../user/User.h")
    assert _changed(before, _prints(repo), "own") == {"far"}


def test_parts_are_not_ambiguous():
    assert source._digest(["ab", "c"]) != source._digest(["a", "bc"])


def test_release_flags_and_tool_files_count(repo, tmp_path, monkeypatch):
    before = _prints(repo)

    def only_sources(after, packages=tuple(PACKAGES)):
        assert _changed(before, after, "own") == set()
        assert _changed(before, after, "sources") == set(packages)

    only_sources(_prints(repo, release="ana.2"))
    for name in ("CXXFLAGS", "LDFLAGS"):
        with monkeypatch.context() as m:
            m.setattr(build, name, getattr(build, name) + " -DMORE")
            only_sources(_prints(repo))
    with monkeypatch.context() as m:
        m.setitem(build.EXEMPT, "user", build.Exempt(flags="-fno-sanitize=vptr"))
        only_sources(_prints(repo), {"user"})

    tools = tmp_path / "tools"
    tools.mkdir()
    for name in (build.ASSERT_HEADER, build.ASSERT_FILE):
        shutil.copy(source.TOOLS / name, tools / name)
    monkeypatch.setattr(source, "TOOLS", tools)  # the same content elsewhere: the same prints
    assert _prints(repo) == before
    for name in (build.ASSERT_HEADER, build.ASSERT_FILE):
        old = (tools / name).read_text()
        (tools / name).write_text(old + "// edited\n")
        only_sources(_prints(repo))
        (tools / name).write_text(old)


def test_flags_text_has_no_machine_path():
    assert str(source.TOOLS) not in source._flags()
    assert build.ASSERT_HEADER in source._flags()


def test_each_file_is_read_once(repo, monkeypatch):
    reads = Counter()
    for method in ("read_bytes", "read_text"):
        real = getattr(Path, method)

        def counted(path, *args, _real=real, **kwargs):
            reads[path] += 1
            return _real(path, *args, **kwargs)

        monkeypatch.setattr(Path, method, counted)
    _write(repo, {"far/Far.cc": "#include <base/Base.h>\n"})  # Base.h is reached twice
    _prints(repo)
    assert reads[repo / "base/Base.h"] == 1
    assert reads[repo / "user/Makefile.am"] == 1
    assert set(reads.values()) == {1}
