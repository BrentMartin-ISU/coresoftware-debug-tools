"""csdebug/full/report.py: the merged report of a run folder. Every file here is written by hand."""

import json
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

import pytest

from csdebug import audit, compile_commands, full, settings
from csdebug.full import job, report

RUN = "20260102T000000Z"
EARLIER = "20260101T000000Z"
NULL = "load of null pointer of type 'int'"
PACKAGES = ["offline/a", "offline/b", "offline/lib", "offline/c", "offline/d", "offline/e", "offline/f"]


def _put(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


class Folder:
    """F with one run of five macros, two of them never submitted."""

    def __init__(self, tmp: Path, rid: str = RUN):
        self.f = tmp / "full"
        self.rundir = self.f / "runs" / rid
        self.prefix = self.f / "cache" / "source"
        self.run = {"id": rid, "whole": True, "commit": "c" * 40, "dirty": False, "release": "ana.1"}
        self.run |= {"macros_commit": "a" * 40, "submitted": [], "not_submitted": {}, "not_run": [], "unreached": []}
        self.run |= {"retry": [], "inputs": {}}
        _put(self.rundir / "run.json", self.run)

    def save(self) -> None:
        _put(self.rundir / "run.json", self.run)

    def submit(self, path: str, number: int | None = None) -> str:
        name = path.removesuffix(".C").replace("/", "__")
        macros = str(self.f / "macros")
        spec = job.JobSpec(
            name=name,
            macro=f"{macros}/{path}",
            macros=macros,
            arguments="",
            events=100,
            lists={},
            snapshot="",
            source="",
            prefix=str(self.prefix),
            out=str(self.rundir / "results" / name),
            seconds=1,
            memory_mib=1,
        )
        _put(self.rundir / "jobs" / f"{name}.json", asdict(spec))
        self.run["submitted"].append(name)
        self.run["inputs"][name] = number
        self.save()
        return name

    def result(
        self,
        path: str,
        status: str = "ran",
        packages: dict[str, str] | None = None,
        findings: Sequence[tuple] = (),
        events: int = 100,
        number: int | None = None,
        seconds: float = 10,
        **more,
    ) -> None:
        name = path.removesuffix(".C").replace("/", "__")
        if name not in self.run["submitted"]:
            self.submit(path, number)
        found, rows = [], []
        for file, line, message, *rest in findings:
            extra = rest[0] if rest else {}
            frames = extra.get("frames", [])
            notes = [{"file": file, "line": line, "col": 1, "message": message}]
            notes += [{"file": p, "line": n, "col": 1, "message": func} for p, n, func in frames]
            one = {"source": "runtime", "file": file, "line": line, "col": 1, "check": "ubsan", "message": message}
            found.append(one | {"evidence": [notes]})
            row = {"count": extra.get("count", 1), "modules": extra.get("modules", [])}
            rows.append(row | {"suspect": extra.get("suspect", False), "lines": extra.get("lines", [line])})
        result = {"name": name, "status": status, "reason": f"{events} events", "events": events, "asked": 100}
        result |= {"seconds": seconds, "peak_mib": 1, "capped": False, "cut": False}
        result |= {"packages": packages or {}, "rows": rows, "findings": found} | more
        _put(self.rundir / "results" / name / "result.json", result)

    def build(self, states: dict[str, str] | None = None, rid: str = "") -> None:
        states = states if states is not None else dict.fromkeys(PACKAGES, "built")
        told = {p: {"state": s, "problem": "", "own": "", "sources": ""} for p, s in states.items()}
        built = {"release": "ana.1", "commit": "c" * 40, "dirty": False, "packages": told, "mixed": {}}
        _put(self.f / "snapshots" / (rid or self.rundir.name) / "build.json", built)

    def report(self, **options) -> str:
        assert report.write_report(self.rundir, **options) == 0
        return (self.rundir / "report.md").read_text(encoding="utf-8")

    def findings(self) -> dict:
        return json.loads((self.rundir / "findings.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def audits(tmp_path, monkeypatch):
    """Never the real audit/ folder."""
    folder = tmp_path / "audit"
    monkeypatch.setattr(audit, "AUDIT", folder)
    return folder


@pytest.fixture
def f(tmp_path):
    one = Folder(tmp_path)
    one.build()
    return one


def _verdict(audits: Path, package: str, message: str, verdict: str, who: str = "B", file: str = "") -> None:
    entry = {"file": file or f"{package}/A.cc", "check": "ubsan", "message": message, "source": "runtime"}
    entry |= {"verdict": verdict, "reason": "r", "who": who, "date": "2026-01-01"}
    text = "[[hit]]\ncount = 1\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in entry.items())
    path = audits / f"{package}.toml"
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    _put(path, old + text)


def test_same_finding_in_two_macros_is_one(f, audits):
    one = ("offline/b/A.cc", 12, NULL, {"count": 3, "modules": ["ModB"], "lines": [12, 15]})
    two = ("offline/b/A.cc", 20, NULL, {"count": 2, "modules": ["Other"], "suspect": True})
    old = ("offline/a/A.cc", 1, "seen before")
    f.result("d/M1.C", findings=[one, old])
    f.result("d/M2.C", findings=[two])
    _put(f.f / "last-full", f"{EARLIER}\n")
    _put(f.f / "runs" / EARLIER / "findings.json", {"version": 1, "findings": [_row("offline/a/A.cc", "seen before")]})
    text = f.report()
    got = f.findings()
    assert got["version"] == 1 and got["since"] == EARLIER
    assert [x["file"] for x in got["findings"]] == ["offline/b/A.cc", "offline/a/A.cc"]
    first, second = got["rows"]
    assert first == {
        "package": "offline/b",
        "macros": {"d/M1.C": 3, "d/M2.C": 2},
        "modules": ["ModB", "Other"],
        "lines": [12, 15, 20],
        "suspect": True,
        "new": True,
        "verdict": "",
    }
    assert (second["package"], second["new"]) == ("offline/a", False)
    assert "`offline/b/A.cc:12`" in text and "also at 15, 20" in text
    assert "`d/M1.C` (3), `d/M2.C` (2)" in text and "ModB, Other" in text and "suspect" in text
    assert text.index("## New findings") < text.index("offline/b/A.cc") < text.index("## Other findings")


def _row(file: str, message: str) -> dict:
    return {
        "source": "runtime",
        "file": file,
        "line": 9,
        "col": 1,
        "check": "ubsan",
        "message": message,
        "evidence": [],
    }


def test_first_line(f, audits, capsys):
    hits = [("offline/a/A.cc", n, f"m-{word}") for n, word in enumerate(["real", "false", "unsure", "draft", "none"])]
    hits += [("offline/a/A.cc", 9, "old one"), ("/elsewhere/x.h", 3, "outside")]
    for word, verdict, who in [("real", "real", "B"), ("false", "false-alarm", "B"), ("unsure", "unsure", "B")]:
        _verdict(audits, "offline/a", f"m-{word}", verdict, who)
    _verdict(audits, "offline/a", "m-draft", "real", "Claude (draft)")
    f.result("d/M1.C", packages={"offline/a": "ran", "offline/b": "ran"}, findings=hits)
    f.result("d/M2.C", packages={"offline/c": "ran"})
    f.result("d/M3.C", status="failed")
    f.run["not_submitted"] = {"d/S.C": {"status": "skipped", "reason": "not wanted"}}
    f.run["not_submitted"]["d/N.C"] = {"status": "no input", "reason": "no files"}
    f.save()
    _put(f.f / "last-full", f"{EARLIER}\n")
    _put(f.f / "runs" / EARLIER / "findings.json", {"version": 1, "findings": [_row("offline/a/A.cc", "old one")]})
    line = "ran 2 of 5 macros, 3 of 7 packages; 4 findings without a verdict, 3 of them new"
    text = f.report()
    assert line in text.splitlines()[:4]
    out = capsys.readouterr().out
    assert out.splitlines() == [line, str(f.rundir / "report.md")]
    assert "- `d/S.C`: skipped: not wanted" in text and "- `d/N.C`: no input: no files" in text
    verdicts = {x["message"]: r["verdict"] for x, r in zip(f.findings()["findings"], f.findings()["rows"], strict=True)}
    assert verdicts["m-real"] == "real" and verdicts["m-draft"] == verdicts["outside"] == ""
    assert "outside every package" in text


def test_a_judged_finding_is_not_new(f, audits):
    _verdict(audits, "offline/a", "judged", "real")
    f.result("d/M.C", findings=[("offline/a/A.cc", 1, "judged")])
    assert "0 findings without a verdict, 0 of them new" in f.report()
    assert f.findings()["rows"][0]["new"] is False and f.findings()["since"] is None


def test_new_is_compared_with_the_same_run_again(f):
    """The final report moves last-full to this run: making it again must not compare the run with itself."""
    f.result("d/M.C", findings=[("offline/a/A.cc", 1, "m")])
    f.report()
    assert (f.f / "last-full").read_text().strip() == RUN
    assert "1 of them new" in f.report() and f.findings()["since"] is None
    (f.rundir / "findings.json").unlink()
    assert "1 of them new" in f.report() and f.findings()["since"] is None


def test_the_comparison_is_kept(f):
    f.result("d/M.C", findings=[("offline/a/A.cc", 1, "m")])
    _put(f.f / "last-full", f"{EARLIER}\n")
    _put(f.f / "runs" / EARLIER / "findings.json", {"version": 1, "findings": []})
    f.report()
    _put(f.f / "last-full", "20270101T000000Z\n")
    f.report()
    assert f.findings()["since"] == EARLIER


def test_earlier_findings_missing(f):
    f.result("d/M.C", findings=[("offline/a/A.cc", 1, "m")])
    _put(f.f / "last-full", f"{EARLIER}\n")
    assert "1 of them new" in f.report()


def test_a_verdict_is_not_carried_to_a_new_message(f, audits):
    _verdict(audits, "offline/a", "old words", "false-alarm")
    f.result("d/M.C", findings=[("offline/a/A.cc", 1, "new words")])
    assert "1 finding without a verdict, 1 of them new" in f.report(stub=True)
    assert f.findings()["rows"][0]["verdict"] == ""
    assert [x.message for x in audit.load(audits / "offline/a.toml")] == ["old words", "new words"]


def test_lost(f, capsys):
    for path in ("d/M1.C", "d/M2.C", "d/M3.C"):
        f.submit(path)
    f.result("d/M1.C")
    text = f.report()
    assert "2 of 3 macros still to come" in text.splitlines()[:6] and "lost" not in text
    assert "- `d/M2.C`: still to come" in text
    assert "2 of 3 macros still to come" in capsys.readouterr().out
    assert not (f.rundir / "ended").exists() and not (f.f / "history.json").exists()
    assert not (f.f / "last-full").exists()
    text = f.report(final=True)
    assert "- `d/M2.C`: lost: no result" in text and "- `d/M3.C`: lost: no result" in text
    assert "still to come" not in text and (f.rundir / "ended").is_file()
    assert "lost: no result" in f.report()  # ended: later reports are final too


def test_all_results_are_final(f):
    f.result("d/M.C")
    f.report()
    assert (f.f / "last-full").read_text().strip() == RUN and (f.f / "history.json").is_file()


@pytest.mark.parametrize("final", [False, True])
def test_failed_build(tmp_path, final):
    f = Folder(tmp_path)
    f.submit("d/M.C")
    states = {"offline/a": "unfinished", "offline/b": "failed", "offline/c": "built", "offline/d": "unfinished"}
    saved = {"release": "ana.1", "packages": {p: {"state": s} for p, s in states.items()}}
    _put(f.f / "cache" / "state.json", saved)
    text = f.report(final=final)
    assert ("the build failed" if final else "the build has not finished") in text
    assert "unfinished: `offline/a`, `offline/d`" in text and "failed: `offline/b`" in text
    for claim in ("offline/c", "nothing found", "## Findings", "## Macros", "## Packages", "d/M.C"):
        assert claim not in text
    assert not (f.f / "history.json").exists() and not (f.f / "last-full").exists()


def test_package_status(f):
    first = {"offline/a": "loaded, no module seen running", "offline/b": "release copy", "offline/lib": "not loaded"}
    second = {"offline/a": "ran", "offline/b": "loaded, no module seen running", "offline/lib": "loaded, a library"}
    third = {"offline/c": "ran", "offline/d": "release copy", "offline/b": "ran"}
    f.result("d/M1.C", packages=first)
    f.result("d/M2.C", packages=second)
    f.result("d/M3.C", status="stopped early", packages=third)
    states = dict.fromkeys(PACKAGES, "built") | {"offline/f": "failed"}
    f.build(states)
    text = f.report()
    got = _groups(text)
    assert got["ran"] == [
        "- `offline/a`: nothing found in 100 events of d/M2.C",
        "- `offline/c`: only in `d/M3.C` (stopped early)",
    ]
    assert got["loaded, a library"] == ["- `offline/lib`: nothing found in 100 events of d/M2.C"]
    assert got["loaded, no module seen running"] == ["- `offline/b`"]
    assert got["release copy"] == ["- `offline/d`: only in `d/M3.C` (stopped early)"]
    assert got["not loaded"] == ["- `offline/e`"] and got["did not build"] == ["- `offline/f`"]
    assert "1 of 7 packages" in text  # c ran only in a macro that was stopped
    assert list(got) == list(report.PACKAGE_STATUS)


def _groups(text: str) -> dict[str, list[str]]:
    """Heading under "## Packages" (without its count) -> its lines."""
    section = text.split("## Packages\n", 1)[1].split("\n## ", 1)[0]
    groups: dict[str, list[str]] = {}
    for line in section.splitlines():
        if line.startswith("### "):
            name = line[4:].rsplit(" (", 1)[0]
            groups[name] = []
        elif line.startswith("- "):
            groups[name].append(line)
    return groups


def test_wording(f):
    f.result("d/M.C", packages={"offline/a": "ran", "offline/b": "ran"}, number=75391)
    f.run |= {"not_run": ["d/Other.C"], "unreached": ["offline/e"]}
    f.save()
    f.result("d/N.C", packages={"offline/b": "ran"}, events=1, findings=[("offline/c/A.cc", 1, "m")])
    text = f.report()
    assert "- `offline/a`: nothing found in 100 events of run 75391\n" in text
    assert "- `offline/b`: nothing found in 100 events of run 75391, 1 event of d/N.C\n" in text
    assert "clean" not in text.lower()
    assert text.rstrip().endswith(
        "This tool cannot see logic bugs, use after free, leaks, uninitialised reads, "
        "or writes past the end of heap arrays."
    )
    assert "left out: `d/Other.C`" in text and "no macro reaches: `offline/e`" in text


def test_wording_names_three_macros_at_most(f):
    for i, events in enumerate([5, 100, 7, 50, 1]):
        f.result(f"d/M{i}.C", packages={"offline/a": "ran"}, events=events)
    assert "nothing found in 100 events of d/M1.C, 50 events of d/M3.C, 7 events of d/M2.C, and 2 more" in f.report()


def test_wording_without_inputs(f):
    f.result("d/M.C", packages={"offline/a": "ran"}, number=75391)
    del f.run["inputs"]
    f.save()
    assert "nothing found in 100 events of d/M.C" in f.report()


def test_findings_in_a_package_say_how_many(f):
    f.result("d/M.C", packages={"offline/a": "ran"}, findings=[("offline/a/A.cc", 1, "m")])
    text = f.report()
    assert "- `offline/a`: 1 finding\n" in text and "nothing found" not in text


def test_markdown_is_escaped(f):
    frames = [(str(f.prefix / "offline/a/A.cc"), n, f"Mod::f{n}<int>()") for n in (3, 4, 5, 6)]
    frames.insert(0, ("/usr/include/x.h", 2, "std::outside()"))
    message = "member access in `T<a_b>` of *p_"
    f.result("d/M.C", findings=[("offline/a/A.cc", 3, message, {"frames": frames})])
    text = f.report()
    assert r"member access in \`T\<a\_b\>\` of \*p\_" in text
    assert "`offline/a/A.cc:3` in `Mod::f3<int>()`" in text
    assert "f5<int>" in text and "f6<int>" not in text and "std::outside" not in text


def test_quieted_counts_are_added_up(f):
    f.result("d/M.C", quieted={"canary": 1, "phool node cast": 2})
    f.result("d/N.C", quieted={"canary": 1})
    f.result("d/Old.C")  # a result.json from before the counts were kept
    assert "\nquieted: canary: 2, phool node cast: 2\n" in f.report()


def test_nothing_quieted_is_not_mentioned(f):
    f.result("d/M.C", quieted={})
    assert "quieted" not in f.report()


def test_something_was_cut(f):
    f.result("d/M.C", cut=True, capped=True)
    assert "- `d/M.C`: ran: 100 events; logs cut; reports capped" in f.report()


def test_stub(f, audits, capsys):
    hits = [("offline/a/A.cc", 1, "one at line 7"), ("offline/a/A.cc", 2, "judged"), ("/x/y.h", 3, "outside")]
    hits.append(("offline/b/A.cc", 4, "two"))
    _verdict(audits, "offline/a", "judged", "real")
    f.result("d/M.C", findings=hits)
    assert report.write_report(f.rundir, stub=True) == 0
    out = capsys.readouterr().out
    for package in ("offline/a", "offline/b"):
        assert f"entries to fill in added to {audits / package}.toml: 1\n" in out
    assert "outside every package, not written: /x/y.h:3" in out
    a, b = audit.load(audits / "offline/a.toml"), audit.load(audits / "offline/b.toml")
    assert [(x.message, x.verdict, x.source, x.count) for x in a] == [
        ("judged", "real", "runtime", 1),
        ("one at line N", "", "runtime", 1),
    ]
    assert [x.message for x in b] == ["two"]
    assert sorted(p.name for p in audits.rglob("*.toml")) == ["a.toml", "b.toml"]
    before = (audits / "offline/a.toml").read_text()
    assert report.write_report(f.rundir, stub=True) == 0
    assert capsys.readouterr().out.count(".toml: 0\n") == 2
    assert (audits / "offline/a.toml").read_text() == before


def test_old_snapshots(f):
    f.result("d/M.C")
    ended, running, gone, last = (f"2025010{n}T000000Z" for n in (1, 2, 3, 4))
    for name in (ended, running, gone, last):
        (f.f / "snapshots" / name).mkdir(parents=True)
    (f.f / "snapshots" / f"{running}.part").mkdir()
    _put(f.f / "runs" / ended / "ended", "")
    (f.f / "runs" / running).mkdir()
    _put(f.f / "runs" / last / "ended", "")
    _put(f.f / "last-full", f"{last}\n")
    f.run["whole"] = False
    f.save()
    text = f.report()
    line = next(x for x in text.splitlines() if "can be deleted" in x)
    assert line.endswith(f"`{ended}`, `{gone}`")
    assert all((f.f / "snapshots" / n).is_dir() for n in (ended, running, gone, last))
    f.run["whole"] = True  # now this run is the last full one, and "last" no longer is
    f.save()
    line = next(x for x in f.report().splitlines() if "can be deleted" in x)
    assert line.endswith(f"`{ended}`, `{gone}`, `{last}`")


def test_last_full(f):
    f.run["whole"] = False
    f.save()
    f.result("d/M.C")
    _put(f.f / "last-full", f"{EARLIER}\n")
    f.report(final=True)
    assert (f.f / "last-full").read_text() == f"{EARLIER}\n"
    f.run["whole"] = True
    f.save()
    f.report()
    assert (f.f / "last-full").read_text() == f"{RUN}\n" and not list(f.f.glob("*.part"))
    _put(f.f / "last-full", "20270101T000000Z\n")
    f.report()
    assert (f.f / "last-full").read_text() == "20270101T000000Z\n"


def test_history(f):
    def old(run: str = EARLIER) -> dict:
        return {"ran": ["offline/e"], "loaded": ["offline/e"], "seconds": 500, "run": run}

    history = {"d/Kept.C": old(), "d/Ran.C": old(), "d/Failed.C": old(), "d/Lost.C": old()}
    history["d/Newer.C"] = old("20270101T000000Z")
    _put(f.f / "history.json", history)
    packages = {"offline/a": "ran", "offline/b": "loaded, no module seen running", "offline/lib": "loaded, a library"}
    packages["offline/c"] = "release copy"
    f.result("d/Ran.C", packages=packages, seconds=30)
    f.result("d/Failed.C", status="failed", packages={"offline/a": "ran"}, seconds=2)
    f.result("d/Newer.C", packages=packages)
    f.result("d/First.C", status="stopped early", packages={"offline/a": "ran"}, seconds=7)
    f.submit("d/Lost.C")
    f.report(final=True)
    got = json.loads((f.f / "history.json").read_text())
    assert got["d/Ran.C"] == {
        "ran": ["offline/a"],
        "loaded": ["offline/a", "offline/b", "offline/lib"],
        "seconds": 30,
        "run": RUN,
    }
    assert got["d/Failed.C"] == {
        "ran": ["offline/a", "offline/e"],
        "loaded": ["offline/a", "offline/e"],
        "seconds": 500,
        "run": RUN,
    }
    assert got["d/First.C"] == {"ran": ["offline/a"], "loaded": ["offline/a"], "seconds": 7, "run": RUN}
    assert got["d/Kept.C"] == got["d/Lost.C"] == old() and got["d/Newer.C"] == old("20270101T000000Z")


def test_bad_result(f):
    f.result("d/Good.C")
    for name, text in [("Cut", '{"status": '), ("Odd", '{"status": "ran"}'), ("List", "[]")]:
        f.submit(f"d/{name}.C")
        _put(f.rundir / "results" / f"d__{name}" / "result.json", text)
    text = f.report()
    for name in ("Cut", "Odd", "List"):
        assert f"- `d/{name}.C`: failed: result.json cannot be read" in text
    assert "ran 1 of 4 macros" in text
    assert list(json.loads((f.f / "history.json").read_text())) == ["d/Good.C"]


def test_bad_audit_file(f, audits, capsys):
    _put(audits / "offline/a.toml", "[[hit]\n")
    f.result("d/M.C", findings=[("offline/a/A.cc", 1, "m")])
    text = f.report(stub=True)
    assert "1 finding without a verdict" in text and "offline/a.toml" in text
    assert (audits / "offline/a.toml").read_text() == "[[hit]\n"


def test_bad_history_is_left_alone(f, capsys):
    _put(f.f / "history.json", "{")
    f.result("d/M.C")
    f.report()
    assert (f.f / "history.json").read_text() == "{" and "history.json" in capsys.readouterr().err


def test_many_findings_stay_short(f):
    f.result("d/M.C", findings=[("offline/a/A.cc", n, f"message {n} x") for n in range(300)])
    text = f.report()
    # message text differs only in a number, so each is its own finding
    assert len(f.findings()["findings"]) == 300 and len(text.splitlines()) < 300 * 6


def test_no_report_without_run_json(tmp_path, capsys):
    assert report.write_report(tmp_path / "runs" / "none") == 2
    assert capsys.readouterr().err.count("\n") == 1


@pytest.fixture
def cli(tmp_path, monkeypatch):
    """A checkout in the current folder and F under this clone; returns a maker of run folders."""
    root, checkout = tmp_path / "clone", tmp_path / "co"
    _put(checkout / ".clang-tidy", "")
    monkeypatch.setattr(settings, "ROOT", root)
    monkeypatch.chdir(checkout)
    home = root / "out" / compile_commands.out_dir(checkout).name

    def make(rid: str) -> Folder:
        one = Folder(home, rid)
        one.build()
        one.result("d/M.C")
        return one

    return make


def test_command(cli, tmp_path, monkeypatch, capsys):
    old, new = cli(EARLIER), cli(RUN)
    (new.rundir.parent / "20270101T000000Z").mkdir()  # no run.json: not a run
    assert full.main(["report"]) == 0
    assert (new.rundir / "report.md").is_file() and not (old.rundir / "report.md").exists()
    assert full.main(["report", EARLIER, "--final"]) == 0
    assert (old.rundir / "ended").is_file()
    (old.rundir / "report.md").unlink()
    monkeypatch.chdir(tmp_path)  # a path needs no checkout
    assert full.main(["report", str(old.rundir)]) == 0
    assert (old.rundir / "report.md").is_file()
    capsys.readouterr()
    assert full.main(["report", EARLIER]) == 2
    assert capsys.readouterr().err.count("\n") == 1


@pytest.mark.parametrize("args", [["20250101T000000Z"], ["./nothing"], []])
def test_command_unknown_run(cli, capsys, args):
    assert full.main(["report", *args]) == 2
    out, err = capsys.readouterr()
    assert not out and err.count("\n") == 1
