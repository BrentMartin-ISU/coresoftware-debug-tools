"""csdebug/sweep.py: the clang-analyzer sweep's baseline (keys, counts, diff, accept, file format)."""

import json
from collections import Counter

import pytest

from csdebug import audit, cases, sweep
from csdebug.clang_tidy import Diagnostic, Note
from csdebug.sweep import Diff, accept, count, diff, key, last_run, load, note_lines, save, summary

NULL = "clang-analyzer-core.NullDereference"


@pytest.fixture(autouse=True)
def no_stack(monkeypatch, tmp_path):
    # no stack on Windows, and nothing written under the real home folder (out_dir is under ~/.cache/csdebug)
    monkeypatch.setattr(sweep, "_env", lambda release: {"G4_MAIN": "/g4"})
    monkeypatch.setattr(sweep.compile_commands, "out_dir", lambda repo: tmp_path / "out")
    monkeypatch.setattr(sweep.stack, "release", lambda: "test-release")  # not the local config


def w(path: str, line: int, msg: str, check: str = NULL) -> Diagnostic:
    return Diagnostic(path, line, 1, "warning", msg, (check,))


def test_moved_line_is_not_new():
    d = diff(count([w("K.cc", 10, "m")]), count([w("K.cc", 40, "m")]), {"K.cc"}, set())
    assert not d.new and not d.fixed


def test_line_number_in_message_normalised():
    assert key(w("K.cc", 1, "Assuming x at line 12"))[2] == "Assuming x at line N"


def test_counts_per_key():
    baseline = count([w("K.cc", 1, "m"), w("K.cc", 2, "m")])
    three = count([w("K.cc", 1, "m"), w("K.cc", 2, "m"), w("K.cc", 3, "m")])
    assert sum(diff(baseline, three, None, set()).new.values()) == 1
    assert sum(diff(baseline, count([w("K.cc", 1, "m")]), None, set()).fixed.values()) == 1


def test_only_analyzer_warnings_counted():
    error = Diagnostic("K.cc", 1, 1, "error", "boom", ())
    assert count([error, w("K.cc", 2, "m", "bugprone-x")]) == Counter()


def test_failed_file_hits_are_unchecked_not_fixed():
    baseline = count([w("K.cc", 1, "m")])
    d = diff(baseline, Counter(), {"K.cc"}, {"K.cc"})
    assert not d.fixed and d.unchecked == baseline


def test_failed_run_keeps_header_hits_unchecked():
    baseline = count([w("K.h", 1, "m")])
    d = diff(baseline, Counter(), None, {"K.cc"})
    assert not d.fixed and d.unchecked == baseline


def test_unchecked_files_ignored():
    d = diff(count([w("Other.cc", 1, "m")]), count([w("K.h", 1, "m")]), {"K.cc"}, set())
    assert not d.new and not d.fixed


def test_full_run_compares_everything():
    d = diff(count([w("Other.cc", 1, "m")]), count([w("K.h", 1, "m")]), None, set())
    assert [k[0] for k in d.new] == ["K.h"] and [k[0] for k in d.fixed] == ["Other.cc"]


def test_accept_keeps_other_files():
    baseline = count([w("K.cc", 1, "old"), w("Other.cc", 1, "m")])
    current = count([w("K.cc", 1, "new")])
    assert accept(baseline, current, {"K.cc"}) == count([w("Other.cc", 1, "m"), w("K.cc", 1, "new")])


def test_accept_full_run_is_current():
    current = count([w("K.cc", 1, "new")])
    assert accept(count([w("Other.cc", 1, "m")]), current, None) == current


def test_save_load_round_trip(tmp_path):
    hits = count([w("K.cc", 1, "m"), w("K.cc", 2, "m"), w("K.h", 1, "n", "clang-analyzer-unix.Malloc")])
    path = tmp_path / "a" / "b" / "baseline.json"
    save(path, hits, "ana.1")
    assert load(path) == (hits, "ana.1")
    assert b"\r" not in path.read_bytes()


def test_missing_baseline_is_none(tmp_path):
    assert load(tmp_path / "nope.json") is None


@pytest.mark.parametrize("text", ["{", "[]", '{"version": 2, "hits": []}', '{"version": 1, "hits": [{"file": 1}]}'])
def test_corrupt_baseline_is_an_error(tmp_path, text):
    path = tmp_path / "bad-baseline.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(RuntimeError, match="bad-baseline.json"):
        load(path)


def test_summary_line():
    k, k2 = key(w("K.cc", 1, "a")), key(w("K.cc", 1, "b"))
    d = Diff(Counter({k: 2}), Counter({k2: 1}), Counter())
    assert summary(d, 7, 1, 83.4) == "sweep: 2 new, 1 fixed, 7 accepted, 1 files failed to compile, took 83s"


def test_accept_refuses_with_compile_failures(tmp_path, monkeypatch, capsys):
    (tmp_path / ".clang-tidy").write_text("", encoding="utf-8")
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "K.cc").write_text("", encoding="utf-8")
    (tmp_path / "p" / "Makefile.am").write_text("x_SOURCES = K.cc\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sweep, "analyze", lambda *a, **k: ([Diagnostic("p/K.cc", 1, 1, "error", "boom", ())], {}, {}))
    baseline = tmp_path / "b.json"
    assert sweep.main(["--accept", "--baseline", str(baseline), "p/K.cc"]) == 2
    assert "p/K.cc" in capsys.readouterr().err
    assert not baseline.exists()


def test_only_the_extra_identical_hit_is_printed(tmp_path, monkeypatch, capsys):
    (tmp_path / ".clang-tidy").write_text("", encoding="utf-8")
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "K.cc").write_text("", encoding="utf-8")
    (tmp_path / "p" / "Makefile.am").write_text("x_SOURCES = K.cc\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    baseline = tmp_path / "b.json"
    save(baseline, count([w("p/K.cc", 1, "m"), w("p/K.cc", 2, "m")]), "test-release")
    three = [w("p/K.cc", 1, "m"), w("p/K.cc", 5, "m"), w("p/K.cc", 9, "m")]
    monkeypatch.setattr(sweep, "analyze", lambda *a, **k: (three, {}, {}))
    assert sweep.main(["--baseline", str(baseline), "p/K.cc"]) == 0
    out, err = capsys.readouterr()
    assert out.splitlines() == [f"p/K.cc:9:1: warning: m [{NULL}]"]
    assert err.splitlines()[-1].startswith("sweep: 1 new, 0 fixed, 2 accepted, 0 files")


def test_any_failure_turns_fixed_into_unchecked():
    # an error in a header marks the header, not the .cc that includes it, so no hit may look fixed
    baseline = count([w("A.cc", 1, "m")])
    d = diff(baseline, Counter(), None, {"K.h"})
    assert not d.fixed and d.unchecked == baseline


def checkout(tmp_path, monkeypatch, seen: list) -> None:
    (tmp_path / ".clang-tidy").write_text("", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "K.cc").write_text("", encoding="utf-8")
    (tmp_path / "sub" / "Makefile.am").write_text("libsub_la_SOURCES = K.cc\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sweep, "analyze", lambda repo, files, *a, **k: (seen.extend(files), ([], {}, {}))[1])


def test_file_arguments_made_repo_relative(tmp_path, monkeypatch):
    seen: list = []
    checkout(tmp_path, monkeypatch, seen)
    assert sweep.main(["--baseline", str(tmp_path / "b.json"), "./sub/K.cc", str(tmp_path / "sub" / "K.cc")]) == 0
    assert seen == ["sub/K.cc", "sub/K.cc"]


def test_missing_file_argument_is_an_error(tmp_path, monkeypatch, capsys):
    seen: list = []
    checkout(tmp_path, monkeypatch, seen)
    assert sweep.main(["--baseline", str(tmp_path / "b.json"), "K.cc"]) == 2
    assert "K.cc" in capsys.readouterr().err and not seen


def test_relative_baseline_is_an_error(tmp_path, monkeypatch, capsys):
    seen: list = []
    checkout(tmp_path, monkeypatch, seen)
    assert sweep.main(["--baseline", "b.json", "sub/K.cc"]) == 2
    assert "absolute" in capsys.readouterr().err and not seen


def test_padding_check_dropped(tmp_path, monkeypatch):
    seen: list = []
    checkout(tmp_path, monkeypatch, seen)
    checks: list = []
    monkeypatch.setattr(sweep, "analyze", lambda repo, files, c, h, **k: (checks.append(c), ([], {}, {}))[1])
    assert sweep.main(["--baseline", str(tmp_path / "b.json"), "sub/K.cc"]) == 0
    assert checks == ["-*,clang-analyzer-*,-clang-analyzer-optin.performance.Padding"]


N1 = Note("K.cc", 3, 5, "'p' initialized here")
N2 = Note("K.h", 7, 1, "Assuming 'q' is null")


def test_note_lines_one_path():
    assert note_lines([(N1, N2)]) == [
        "    K.cc:3:5: note: 'p' initialized here",
        "    K.h:7:1: note: Assuming 'q' is null",
    ]


def test_note_lines_two_paths():
    assert note_lines([(N1,), (N2,)]) == [
        "  path 1 of 2:",
        "    K.cc:3:5: note: 'p' initialized here",
        "  path 2 of 2:",
        "    K.h:7:1: note: Assuming 'q' is null",
    ]


def test_new_hit_prints_its_notes(tmp_path, monkeypatch, capsys):
    seen: list = []
    checkout(tmp_path, monkeypatch, seen)
    hit = w("sub/K.cc", 9, "Called C++ object pointer is null")
    monkeypatch.setattr(sweep, "analyze", lambda *a, **k: ([hit], {}, {hit: [(N1, N2)]}))
    assert sweep.main(["--baseline", str(tmp_path / "b.json"), "sub/K.cc"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"sub/K.cc:9:1: warning: Called C++ object pointer is null [{NULL}]",
        "    K.cc:3:5: note: 'p' initialized here",
        "    K.h:7:1: note: Assuming 'q' is null",
    ]


def test_last_run_has_findings(tmp_path, monkeypatch):
    """The last-run file: the run's own fields beside the findings (finding.to_json), written without --accept."""
    seen: list = []
    checkout(tmp_path, monkeypatch, seen)
    hit = w("sub/K.cc", 9, "m")
    monkeypatch.setattr(sweep, "analyze", lambda *a, **k: ([hit], {}, {hit: [(N1,)]}))
    monkeypatch.setattr(sweep.compile_commands, "package_sources", lambda repo, p: ["sub/K.cc"])  # a full run
    baseline = tmp_path / "b.json"
    assert sweep.main(["--package", "sub", "--baseline", str(baseline)]) == 0
    assert last_run(baseline) == tmp_path / "b.last.json" and not baseline.exists()
    data = json.loads(last_run(baseline).read_text(encoding="utf-8"))
    assert data["version"] == 1 and data["files"] == ["sub/K.cc"] and data["failed"] == [] and "hits" not in data
    assert {"package", "finished", "not_built", "failed_built", "release", "seconds"} <= set(data)
    assert data["findings"] == [
        {
            "source": "static",
            "file": "sub/K.cc",
            "line": 9,
            "col": 1,
            "check": NULL,
            "message": "m",
            "evidence": [[{"file": "K.cc", "line": 3, "col": 5, "message": "'p' initialized here"}]],
        }
    ]


def test_subset_run_keeps_the_full_runs_last_run(tmp_path, monkeypatch):
    # the write-up reads the last-run file: a run on a few files must not replace the full run's hits and paths
    seen: list = []
    checkout(tmp_path, monkeypatch, seen)
    monkeypatch.setattr(sweep, "analyze", lambda *a, **k: ([], {}, {}))
    baseline = tmp_path / "b.json"
    last_run(baseline).write_text('{"full": true}\n', encoding="utf-8")
    assert sweep.main(["--baseline", str(baseline), "sub/K.cc"]) == 0
    assert last_run(baseline).read_text(encoding="utf-8") == '{"full": true}\n'


def package(tmp_path, monkeypatch, makefile: str, files: dict[str, list], calls: list, pkg: str = "pkg") -> None:
    """A checkout holding package pkg (its Makefile.am and .cc files); analyze returns files' diagnostics."""
    (tmp_path / ".clang-tidy").write_text("", encoding="utf-8")
    (tmp_path / pkg).mkdir(parents=True)
    (tmp_path / pkg / "Makefile.am").write_text(makefile, encoding="utf-8")
    for name in files:
        (tmp_path / pkg / name).write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    def fake(repo, names, checks, header_filter, extra=(), folder=None, env=None):
        calls.append({"files": names, "header_filter": header_filter, "extra": list(extra), "env": env})
        return [d for n in names for d in files[n.rsplit("/", 1)[-1]]], {}, {}

    monkeypatch.setattr(sweep, "analyze", fake)


MAKE = "libpkg_la_SOURCES = \\\n  A.cc\n"


def test_package_flags_and_header_filter_passed(tmp_path, monkeypatch):
    calls: list = []
    package(tmp_path, monkeypatch, MAKE + "AM_CPPFLAGS = -DX -I${G4_MAIN}/include\n", {"A.cc": []}, calls)
    assert sweep.main(["--package", "pkg", "--baseline", str(tmp_path / "b.json")]) == 0
    [call] = calls
    assert call["extra"] == ["-DX", "-I/g4/include"] and call["header_filter"] == "pkg"
    assert call["files"] == ["pkg/A.cc"] and call["env"] == {"G4_MAIN": "/g4"}


def test_named_file_selects_its_package(tmp_path, monkeypatch):
    calls: list = []
    package(tmp_path, monkeypatch, MAKE + "AM_CPPFLAGS = -DX\n", {"A.cc": []}, calls)
    assert sweep.main(["--baseline", str(tmp_path / "b.json"), "pkg/A.cc"]) == 0
    assert calls[0]["extra"] == ["-DX"]


def test_not_built_listed(tmp_path, monkeypatch, capsys):
    calls: list = []
    package(tmp_path, monkeypatch, MAKE, {"A.cc": [], "Dead.cc": []}, calls)
    baseline = tmp_path / "b.json"
    assert sweep.main(["--package", "pkg", "--baseline", str(baseline)]) == 0
    assert "not built: pkg/Dead.cc" in capsys.readouterr().out.splitlines()
    assert json.loads(last_run(baseline).read_text(encoding="utf-8"))["not_built"] == ["pkg/Dead.cc"]


def test_not_built_failure_does_not_block_accept(tmp_path, monkeypatch, capsys):
    calls: list = []
    error = Diagnostic("pkg/Dead.cc", 1, 1, "error", "boom", ())
    package(tmp_path, monkeypatch, MAKE, {"A.cc": [], "Dead.cc": [error]}, calls)
    baseline = tmp_path / "b.json"
    save(baseline, count([w("pkg/A.cc", 1, "gone")]), "test-release")
    assert sweep.main(["--package", "pkg", "--accept", "--baseline", str(baseline)]) == 0
    assert any(row.startswith("not checked: pkg/A.cc") for row in capsys.readouterr().out.splitlines())


def test_commented_wildcard_continued_line_is_not_built(tmp_path, monkeypatch, capsys):
    calls: list = []
    make = "libpkg_la_SOURCES = A.cc\n# disabled \\\nlibx_la_SOURCES = $(wildcard *.cc)\n"
    package(tmp_path, monkeypatch, make, {"A.cc": [], "Dead.cc": []}, calls)
    assert sweep.main(["--package", "pkg", "--baseline", str(tmp_path / "b.json")]) == 0
    assert "not built: pkg/Dead.cc" in capsys.readouterr().out.splitlines()


def test_filter_out_dict_failure_does_not_block_accept(tmp_path, monkeypatch):
    calls: list = []
    error = Diagnostic("pkg/Broken_Dict.cc", 1, 1, "error", "boom", ())
    make = "S = $(filter-out %_Dict.cc,$(wildcard *.cc))\n"
    package(tmp_path, monkeypatch, make, {"A.cc": [], "Broken_Dict.cc": [error]}, calls)
    assert sweep.main(["--package", "pkg", "--accept", "--baseline", str(tmp_path / "b.json")]) == 0


def test_built_failure_still_blocks_accept(tmp_path, monkeypatch):
    calls: list = []
    error = Diagnostic("pkg/A.cc", 1, 1, "error", "boom", ())
    package(tmp_path, monkeypatch, MAKE, {"A.cc": [error]}, calls)
    assert sweep.main(["--package", "pkg", "--accept", "--baseline", str(tmp_path / "b.json")]) == 2


def test_not_built_error_in_a_header_does_not_block_accept(tmp_path, monkeypatch, capsys):
    # trackreco: only the unbuilt PHActsGSF.cc includes trackbase/ActsGsfTrackFittingAlgorithm.h, which fails
    calls: list = []
    header_error = Diagnostic("other/H.h", 3, 1, "error", "boom", ("clang-diagnostic-error",))
    package(tmp_path, monkeypatch, MAKE, {"A.cc": [w("pkg/A.cc", 1, "m")], "Dead.cc": [header_error]}, calls)
    baseline = tmp_path / "b.json"
    assert sweep.main(["--package", "pkg", "--baseline", str(baseline), "--accept"]) == 0
    assert [c["files"] for c in calls] == [["pkg/A.cc"], ["pkg/Dead.cc"]]
    assert load(baseline) == (count([w("pkg/A.cc", 1, "m")]), "test-release")


def test_unknown_flag_reported(tmp_path, monkeypatch, capsys):
    calls: list = []
    package(tmp_path, monkeypatch, MAKE + "AM_CPPFLAGS = -O2\n", {"A.cc": []}, calls)
    assert sweep.main(["--package", "pkg", "--baseline", str(tmp_path / "b.json")]) == 0
    assert "sweep: flag not understood in pkg/Makefile.am: -O2" in capsys.readouterr().err


def test_package_without_makefile_is_an_error(tmp_path, monkeypatch, capsys):
    calls: list = []
    package(tmp_path, monkeypatch, MAKE, {"A.cc": []}, calls)
    (tmp_path / "nomake").mkdir()
    assert sweep.main(["--package", "nomake", "--baseline", str(tmp_path / "b.json")]) == 2
    assert "Makefile.am" in capsys.readouterr().err and not calls


def test_file_outside_package_is_an_error(tmp_path, monkeypatch, capsys):
    calls: list = []
    package(tmp_path, monkeypatch, MAKE, {"A.cc": []}, calls)
    (tmp_path / "other.cc").write_text("", encoding="utf-8")
    assert sweep.main(["--package", "pkg", "--baseline", str(tmp_path / "b.json"), "other.cc"]) == 2
    assert "other.cc" in capsys.readouterr().err and not calls


def kfp_layout(tmp_path, monkeypatch):
    monkeypatch.setattr(sweep.compile_commands, "out_dir", lambda repo: tmp_path / "out")
    old = tmp_path / "out" / "sweep-baseline.json"
    new = sweep.baseline_path(tmp_path, sweep.compile_commands.KFP)
    return old, new


def test_migration_moves_old_kfp_files(tmp_path, monkeypatch):
    old, new = kfp_layout(tmp_path, monkeypatch)
    old.parent.mkdir(parents=True)
    old.write_text("b", encoding="utf-8")
    last_run(old).write_text("l", encoding="utf-8")
    moved = sweep.migrate(tmp_path)
    assert moved is not None and "moved" in moved
    assert new.read_text(encoding="utf-8") == "b" and last_run(new).read_text(encoding="utf-8") == "l"
    assert not old.exists() and sweep.migrate(tmp_path) is None
    assert new.parent.name == "sweep" and new.name == "offline__packages__KFParticle_sPHENIX.json"


def test_migration_never_overwrites(tmp_path, monkeypatch):
    old, new = kfp_layout(tmp_path, monkeypatch)
    for p in (old, new):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x", encoding="utf-8")
    with pytest.raises(RuntimeError, match="sweep-baseline.json"):
        sweep.migrate(tmp_path)
    assert old.exists() and new.exists()


def test_last_run_has_finished_and_package(tmp_path, monkeypatch):
    calls: list = []
    package(tmp_path, monkeypatch, MAKE, {"A.cc": []}, calls)
    baseline = tmp_path / "b.json"
    assert sweep.main(["--package", "pkg", "--baseline", str(baseline)]) == 0
    data = json.loads(last_run(baseline).read_text(encoding="utf-8"))
    assert data["package"] == "pkg" and data["finished"].endswith("+00:00")


def listing(tmp_path, monkeypatch, capsys) -> list[str]:
    monkeypatch.setattr(sweep.compile_commands, "out_dir", lambda repo: tmp_path / "out")
    assert sweep.main(["--list-packages"]) == 0
    return capsys.readouterr().out.splitlines()


def test_list_packages_never_run_and_corrupt(tmp_path, monkeypatch, capsys):
    calls: list = []
    package(tmp_path, monkeypatch, MAKE, {"A.cc": []}, calls)
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "Makefile.am").write_text("", encoding="utf-8")
    (tmp_path / "other" / "B.cc").write_text("", encoding="utf-8")
    (tmp_path / "headers").mkdir()
    (tmp_path / "headers" / "Makefile.am").write_text("", encoding="utf-8")  # no .cc: not listed
    monkeypatch.setattr(sweep.compile_commands, "out_dir", lambda repo: tmp_path / "out")  # before any path
    bad = last_run(sweep.baseline_path(tmp_path, "other"))
    bad.parent.mkdir(parents=True)
    bad.write_text("{", encoding="utf-8")
    rows = listing(tmp_path, monkeypatch, capsys)
    assert rows == ["other  last run unreadable (" + str(bad) + ")", "pkg  never run"]


def test_list_packages_after_a_run(tmp_path, monkeypatch, capsys):
    calls: list = []
    error = Diagnostic("pkg/Dead.cc", 1, 1, "error", "boom", ())
    package(
        tmp_path, monkeypatch, MAKE, {"A.cc": [w("pkg/A.cc", 3, "m"), w("pkg/A.cc", 5, "n")], "Dead.cc": [error]}, calls
    )
    monkeypatch.setattr(sweep.compile_commands, "out_dir", lambda repo: tmp_path / "out")
    baseline = sweep.baseline_path(tmp_path, "pkg")
    save(baseline, count([w("pkg/A.cc", 9, "m")]), "test-release")
    assert sweep.main(["--package", "pkg"]) == 0
    capsys.readouterr()
    [row] = listing(tmp_path, monkeypatch, capsys)
    assert row.startswith("pkg  2 files, 1 failed, 1 not built, 2 hits, 1 new since baseline, run 20")


def test_bool_count_rejected(tmp_path):
    path = tmp_path / "bool-baseline.json"
    path.write_text(
        '{"version": 1, "hits": [{"file": "K.cc", "check": "c", "message": "m", "count": true}]}', encoding="utf-8"
    )
    with pytest.raises(RuntimeError, match="bool-baseline.json"):
        load(path)


def test_unwritable_baseline_folder(tmp_path, monkeypatch, capsys):
    calls: list = []
    package(tmp_path, monkeypatch, MAKE, {"A.cc": []}, calls)
    (tmp_path / "afile").write_text("", encoding="utf-8")  # a file where the baseline's folder should be
    assert sweep.main(["--package", "pkg", "--accept", "--baseline", str(tmp_path / "afile" / "b.json")]) == 2
    assert "cannot write" in capsys.readouterr().err


def test_subset_note_printed(tmp_path, monkeypatch, capsys):
    calls: list = []
    package(tmp_path, monkeypatch, MAKE, {"A.cc": []}, calls)
    assert sweep.main(["--baseline", str(tmp_path / "b.json"), "pkg/A.cc"]) == 0
    assert "sweep: subset run, header hits not compared" in capsys.readouterr().err.splitlines()


def test_no_baseline_note_printed(tmp_path, monkeypatch, capsys):
    calls: list = []
    package(tmp_path, monkeypatch, MAKE, {"A.cc": []}, calls)
    assert sweep.main(["--package", "pkg", "--baseline", str(tmp_path / "b.json")]) == 0
    err = capsys.readouterr().err.splitlines()
    assert "sweep: no baseline yet, every hit is new (run with --accept to keep them)" in err


def test_last_run_records_built_failures_and_release(tmp_path, monkeypatch):
    calls: list = []
    a_error = Diagnostic("pkg/A.cc", 2, 1, "error", "boom", ("clang-diagnostic-error",))
    h_error = Diagnostic("other/H.h", 3, 1, "error", "boom", ("clang-diagnostic-error",))
    package(tmp_path, monkeypatch, MAKE, {"A.cc": [a_error], "Dead.cc": [h_error]}, calls)
    monkeypatch.setattr(sweep.stack, "release", lambda: "ana.590")
    baseline = tmp_path / "b.json"
    assert sweep.main(["--package", "pkg", "--baseline", str(baseline)]) == 0
    run_ = json.loads(last_run(baseline).read_text(encoding="utf-8"))
    assert run_["failed_built"] == ["pkg/A.cc"] and run_["failed"] == ["other/H.h", "pkg/A.cc"]
    assert run_["release"] == "ana.590"


def test_list_packages_shows_done(tmp_path, monkeypatch, capsys):
    calls: list = []
    package(tmp_path, monkeypatch, MAKE, {"A.cc": [w("pkg/A.cc", 3, "m")]}, calls)
    target = tmp_path / "audit.toml"
    monkeypatch.setattr(audit, "audit_path", lambda package: target)
    assert sweep.main(["--package", "pkg"]) == 0
    result = cases.result_path()
    result.parent.mkdir(parents=True, exist_ok=True)
    result.write_text(json.dumps({"ok": True, "release": "test-release", "failed": []}), encoding="utf-8")
    capsys.readouterr()
    blind = sum(e.get("flagged") is False for e in cases.load_expected().values())
    assert listing(tmp_path, monkeypatch, capsys)[0].endswith(
        f", 1 without verdict, {blind} blind spots, not done: 1 hits without a verdict"
    )
    target.write_text(audit.stub_text([(("static", "pkg/A.cc", NULL, "m"), 1)], "d").replace('verdict = ""', 'verdict = "real"')
                      .replace('reason = ""', 'reason = "r"').replace('who = ""', 'who = "B"'), encoding="utf-8")  # fmt: skip
    assert listing(tmp_path, monkeypatch, capsys)[0].endswith(f", 0 without verdict, {blind} blind spots, done")


def test_packages_under_a_hidden_ancestor(tmp_path):
    checkout = tmp_path / ".work" / "co"
    for package in ("offline/packages/a", "offline/.hidden/b"):
        (checkout / package).mkdir(parents=True)
        (checkout / package / "Makefile.am").write_text("")
        (checkout / package / "x.cc").write_text("")
    assert sweep.packages(checkout) == ["offline/packages/a"]


def test_old_baseline_has_no_release(tmp_path):
    path = tmp_path / "b.json"
    path.write_text('{"version": 1, "hits": []}', encoding="utf-8")
    assert load(path) == (Counter(), None)


@pytest.mark.parametrize("release", ["5", '""', "null"])
def test_bad_release_is_unreadable(tmp_path, release):
    path = tmp_path / "bad-release.json"
    path.write_text(f'{{"version": 1, "release": {release}, "hits": []}}', encoding="utf-8")
    with pytest.raises(RuntimeError, match="bad-release.json"):
        load(path)


def test_last_run_writes_the_given_release(tmp_path):
    path = tmp_path / "last.json"
    sweep._write_last_run(path, "pkg", "ana.7", [], [], set(), set(), 1.0, [], {})
    assert json.loads(path.read_text(encoding="utf-8"))["release"] == "ana.7"


def test_release_looked_up_once(tmp_path, monkeypatch):
    calls: list = []
    package(tmp_path, monkeypatch, MAKE, {"A.cc": []}, calls)
    links = iter(["ana.1", "ana.2", "ana.3"])  # the stack's ana link moving during the run
    monkeypatch.setattr(sweep.stack, "release", lambda: next(links))
    monkeypatch.setattr(sweep, "_env", lambda release: {"release": release})
    baseline = tmp_path / "b.json"
    assert sweep.main(["--package", "pkg", "--accept", "--baseline", str(baseline)]) == 0
    assert calls[0]["env"] == {"release": "ana.1"}
    assert json.loads(last_run(baseline).read_text(encoding="utf-8"))["release"] == "ana.1"
    assert load(baseline) == (Counter(), "ana.1")


def mismatched(tmp_path, monkeypatch, calls: list):
    package(tmp_path, monkeypatch, MAKE, {"A.cc": []}, calls)
    baseline = tmp_path / "b.json"
    save(baseline, count([w("pkg/A.cc", 1, "m")]), "ana.1")
    return baseline


MISMATCH = "was made with ana.1, this run uses test-release: new and fixed hits may come from the release change"


def test_accept_refused_on_release_mismatch(tmp_path, monkeypatch, capsys):
    calls: list = []
    baseline = mismatched(tmp_path, monkeypatch, calls)
    before = baseline.read_bytes()
    assert sweep.main(["--package", "pkg", "--accept", "--baseline", str(baseline)]) == 2
    err = capsys.readouterr().err
    assert MISMATCH in err
    assert (
        'not accepting: the baseline was made with ana.1, this run uses test-release; pin SPHENIX_RELEASE = "ana.1"'
        in err
    )
    assert "move the baseline aside to start one for test-release" in err
    assert not calls and baseline.read_bytes() == before  # refused before the analysis


def test_release_mismatch_warns_and_compares(tmp_path, monkeypatch, capsys):
    calls: list = []
    baseline = mismatched(tmp_path, monkeypatch, calls)
    assert sweep.main(["--package", "pkg", "--baseline", str(baseline)]) == 0
    out, err = capsys.readouterr()
    assert f"sweep: baseline {baseline} {MISMATCH}" in err.splitlines()
    assert out.startswith("fixed: pkg/A.cc") and calls


def test_missing_release_warns_and_accept_writes_it(tmp_path, monkeypatch, capsys):
    calls: list = []
    package(tmp_path, monkeypatch, MAKE, {"A.cc": []}, calls)
    baseline = tmp_path / "b.json"
    baseline.write_text('{"version": 1, "hits": []}', encoding="utf-8")
    assert sweep.main(["--package", "pkg", "--accept", "--baseline", str(baseline)]) == 0
    note = f"sweep: baseline {baseline} records no release; this run uses test-release (a full --accept records it)"
    assert capsys.readouterr().err.splitlines().count(note) == 1
    assert load(baseline) == (Counter(), "test-release")
    assert sweep.main(["--package", "pkg", "--baseline", str(baseline)]) == 0
    assert "release" not in capsys.readouterr().err


def test_subset_accept_keeps_an_unknown_release(tmp_path, monkeypatch):
    package(tmp_path, monkeypatch, MAKE, {"A.cc": []}, [])
    baseline = tmp_path / "b.json"
    row = '{"file": "pkg/B.cc", "check": "clang-analyzer-x", "message": "m", "count": 1}'
    baseline.write_text(f'{{"version": 1, "hits": [{row}]}}', encoding="utf-8")
    assert sweep.main(["--accept", "--baseline", str(baseline), "pkg/A.cc"]) == 0
    assert load(baseline) == (Counter({("pkg/B.cc", "clang-analyzer-x", "m"): 1}), None)  # B.cc was not checked


def test_subset_accept_records_the_release_of_a_new_or_matching_baseline(tmp_path, monkeypatch):
    package(tmp_path, monkeypatch, MAKE, {"A.cc": []}, [])
    baseline = tmp_path / "b.json"
    for _ in ("new", "matching"):
        assert sweep.main(["--accept", "--baseline", str(baseline), "pkg/A.cc"]) == 0
        assert load(baseline) == (Counter(), "test-release")


def test_list_packages_names_a_release_mismatch(tmp_path, monkeypatch, capsys):
    package(tmp_path, monkeypatch, MAKE, {"A.cc": []}, [])
    monkeypatch.setattr(sweep.compile_commands, "out_dir", lambda repo: tmp_path / "out")
    save(sweep.baseline_path(tmp_path, "pkg"), Counter(), "ana.1")
    assert sweep.main(["--package", "pkg"]) == 0
    capsys.readouterr()
    [row] = listing(tmp_path, monkeypatch, capsys)
    assert "0 new since baseline (made with ana.1, this run used test-release), run 20" in row
