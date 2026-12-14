"""csdebug/clang_tidy.py: clang-tidy's output read into diagnostics with repo-relative paths (the pure part)."""

from csdebug.clang_tidy import Diagnostic, parse_diagnostics

REPO = "/mnt/c/U/coresoftware"


def test_parse_warning_with_checks():
    text = f"{REPO}/offline/a/B.cc:12:3: warning: msg here [bugprone-x,cert-y]\n"
    assert parse_diagnostics(text, REPO) == [
        Diagnostic("offline/a/B.cc", 12, 3, "warning", "msg here", ("bugprone-x", "cert-y"))
    ]


def test_paths_made_repo_relative():
    text = "C:\\Users\\u\\Coresoftware\\x\\Y.h:1:1: warning: m [c]\n"
    assert [d.path for d in parse_diagnostics(text, "c:/users/u/coresoftware")] == ["x/Y.h"]


def test_relative_path_kept():
    assert parse_diagnostics("x/Y.h:4:2: warning: m [c]\n", REPO)[0].path == "x/Y.h"


def test_error_without_checks():
    d = parse_diagnostics(f"{REPO}/K.cc:5:1: error: unknown type name 'Foo'\n", REPO)[0]
    assert (d.level, d.checks, d.message) == ("error", (), "unknown type name 'Foo'")


def test_notes_and_chatter_ignored():
    text = (
        f"{REPO}/K.cc:5:1: note: declared here\n"
        "12 warnings generated.\n"
        "    int x = 0;\n"
        "        ^\n"
        "Suppressed 12 warnings (12 in non-user code).\n"
    )
    assert parse_diagnostics(text, REPO) == []


def test_header_warning_deduplicated():
    line = f"{REPO}/K.h:7:1: warning: m [c]\n"
    assert len(parse_diagnostics(line + line, REPO)) == 1


def test_tool_failed_only_when_nonzero_without_an_error():
    from csdebug.clang_tidy import tool_failed

    warning = Diagnostic("K.cc", 1, 1, "warning", "m", ("c",))
    error = Diagnostic("K.cc", 1, 1, "error", "m", ())
    assert tool_failed(1, [warning]) and tool_failed(1, [])  # a crash next to older warnings is a failure
    assert not tool_failed(1, [error]) and not tool_failed(0, [])  # compile errors are results


def test_release_without_offline_main_is_named():
    import pytest

    from csdebug.stack import check_env

    with pytest.raises(RuntimeError, match="ana.nosuch"):
        check_env({"PATH": "/usr/bin"}, "ana.nosuch", "/s/setup.sh")
    check_env({"PATH": "/p", "OFFLINE_MAIN": "/o", "ROOTSYS": "/r", "OPT_SPHENIX": "/s"}, "ana.590", "/s/setup.sh")


def notes_text(*rows: str) -> str:
    return "".join(f"{REPO}/{r}\n" if ":" in r.split(" ", 1)[0] else f"{r}\n" for r in rows)


def test_notes_attach_to_the_warning_before_them():
    from csdebug.clang_tidy import Note, parse_paths

    text = notes_text("A.cc:1:1: warning: a [c]", "B.cc:2:1: warning: b [c]", "B.cc:1:3: note: n1", "B.h:4:2: note: n2")
    paths = parse_paths(text, REPO)
    a, b = parse_diagnostics(text, REPO)
    assert paths[a] == [] and paths[b] == [(Note("B.cc", 1, 3, "n1"), Note("B.h", 4, 2, "n2"))]


def test_snippet_lines_do_not_end_a_path():
    from csdebug.clang_tidy import parse_paths

    text = notes_text(
        "K.cc:9:1: warning: m [c]", "K.cc:3:1: note: n1", "   12 |   x->f();", "      |   ^", "K.cc:5:1: note: n2"
    )
    assert [len(p) for p in parse_paths(text, REPO)[parse_diagnostics(text, REPO)[0]]] == [2]


def test_two_paths_one_hit():
    from csdebug.clang_tidy import parse_paths

    text = notes_text(
        "K.h:7:1: warning: m [c]",
        "A.cc:1:1: note: via A",
        "K.h:7:1: warning: m [c]",
        "B.cc:1:1: note: via B",
        "K.h:7:1: warning: m [c]",
        "A.cc:1:1: note: via A",
    )
    paths = parse_paths(text, REPO)
    assert len(parse_diagnostics(text, REPO)) == 1 and len(paths) == 1
    assert [[n.message for n in p] for p in next(iter(paths.values()))] == [["via A"], ["via B"]]


def test_notes_after_an_error_are_dropped():
    from csdebug.clang_tidy import parse_paths

    text = notes_text("K.cc:9:1: warning: m [c]", "K.cc:10:1: error: boom", "K.cc:3:1: note: n1")
    warning = parse_diagnostics(text, REPO)[0]
    assert parse_paths(text, REPO)[warning] == []


def test_parse_diagnostics_unchanged_by_notes():
    with_notes = notes_text(
        "K.cc:9:1: warning: m [c]", "K.cc:3:1: note: n1", "K.h:1:1: warning: h [d]", "K.h:2:1: note: n2"
    )
    without = notes_text("K.cc:9:1: warning: m [c]", "K.h:1:1: warning: h [d]")
    assert parse_diagnostics(with_notes, REPO) == parse_diagnostics(without, REPO)
