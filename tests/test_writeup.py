"""csdebug/writeup.py: the sweep write-up rendered from last runs, the cases result and the audits."""

from pathlib import Path

from csdebug.audit import DRAFT, RULE, Entry
from csdebug.writeup import render

NULL = "clang-analyzer-core.NullDereference"
LEAK = "clang-analyzer-cplusplus.NewDeleteLeaks"
CASES_OK = {"ok": True, "release": "r", "failed": [], "finished": "2026-12-13T10:00:00+00:00"}
BLIND = [("overflow_after_guard", "no array-bounds check")]


def hit(file: str, line: int, message: str, check: str = NULL, paths=()) -> dict:
    """One static finding as a last-run file holds it; paths are its evidence."""
    fields = {"source": "static", "file": file, "line": line, "col": 1, "check": check, "message": message}
    return {**fields, "evidence": [list(p) for p in paths]}


def run_with(*hits: dict) -> dict:
    return {
        "version": 1,
        "files": ["p/A.cc"],
        "not_built": [],
        "failed": [],
        "failed_built": [],
        "release": "r",
        "finished": "2026-12-13T11:00:00+00:00",
        "findings": list(hits),
    }


def entry(message: str, verdict: str, count: int = 1, who: str = "Brent", file: str = "p/A.cc") -> Entry:
    return Entry(file, NULL, message, count, verdict, f"why {message}", who, "2026-12-13")


def one(run: dict | None, entries: list[Entry]) -> str:
    return render([("p", run, entries)], CASES_OK, BLIND, "/home/u")


def test_order_real_unsure_false_alarm():
    run = run_with(hit("p/A.cc", 1, "fa"), hit("p/A.cc", 2, "re"), hit("p/A.cc", 3, "un"))
    text = one(run, [entry("fa", "false-alarm"), entry("re", "real"), entry("un", "unsure")])
    real, unsure, tail = text.index("### real"), text.index("### unsure"), text.index("## False alarms")
    assert real < text.index("why re") < unsure < text.index("why un") < tail < text.index("why fa")


def test_needs_verdict_section():
    run = run_with(
        hit("p/A.cc", 1, "unjudged"), hit("p/A.cc", 2, "twice"), hit("p/A.cc", 3, "twice"), hit("p/B.cc", 4, "new")
    )
    run["findings"].append(hit("p/A.cc", 5, "drafted"))
    entries = [
        entry("twice", "real"),
        Entry("p/B.cc", NULL, "old", 1, "real", "r", "Brent", "d"),
        entry("drafted", "real", who=DRAFT),
    ]
    text = one(run, entries)
    section = text[text.index("### needs a verdict") : text.index("## False alarms")]
    for words in ("unjudged", "count 1 → 2", "carried (was: old)", f"draft by {DRAFT}: real"):
        assert words in section


def test_false_alarms_at_the_end_per_package():
    # drafted and confirmed false alarms leave the package sections; drafts keep their label
    one_run = run_with(hit("p/A.cc", 1, "fa"), hit("p/A.cc", 2, "fd"), hit("p/A.cc", 3, "re"))
    entries = [entry("fa", "false-alarm"), entry("fd", "false-alarm", who=DRAFT), entry("re", "real", who=DRAFT)]
    text = render([("p", one_run, entries), ("q", run_with(), [])], CASES_OK, BLIND, "/home/u")
    body, tail = text[: text.index("## False alarms")], text[text.index("## False alarms") :]
    assert "why fa" not in body and "why fd" not in body and "why re" in body
    assert tail.index("### p") < tail.index("why fa") and f"draft by {DRAFT}: false-alarm: why fd" in tail
    assert "### q" not in tail


def test_zero_hits_not_clean():
    text = one(run_with(), [])
    assert "1 blind spots" in text and "clean" not in text.lower()


def test_never_run_counted():
    text = render([("p", None, []), ("q", None, [])], CASES_OK, BLIND, "/home/u")
    assert "2 packages never run" in text


def test_home_folder_hidden():
    note = {"file": "/home/u/x/y.h", "line": 3, "col": 1, "message": "Assuming 'p' is null"}
    text = one(run_with(hit("p/A.cc", 1, "m", paths=[[note]])), [])
    assert "~/x/y.h:3:1: note: Assuming 'p' is null" in text and "/home/u" not in text


def test_orphans_listed():
    text = one(run_with(), [entry("gone", "real", file="p/Gone.cc")])
    assert "why gone" in text[text.index("### verdicts that match no hit") :]


def test_unreadable_run_is_a_row():
    text = one({"unreadable": "last run unreadable (x.json)"}, [])
    assert "last run unreadable (x.json)" in text


def test_cases_and_done_line():
    text = one(run_with(hit("p/A.cc", 1, "m")), [entry("m", "real")])
    assert "cases: ok on r" in text and "\ndone\n" in text
    assert "not done: 1 hits without a verdict" in one(run_with(hit("p/A.cc", 1, "m")), [])


def test_zero_hits_row_shows_blind_spots():
    # the spec: "the package line always shows the blind-spot list beside it", the summary row included
    text = render([("p", run_with(), [])], CASES_OK, BLIND, "/home/u")
    [row] = [line for line in text.splitlines() if line.startswith("| p |")]
    assert row.endswith("| done, 1 blind spots |")


def test_row_counts_drafts_beside_verdicts():
    run = run_with(hit("p/A.cc", 1, "fa"), hit("p/A.cc", 2, "fd"), hit("p/A.cc", 3, "rd"))
    entries = [entry("fa", "false-alarm"), entry("fd", "false-alarm", who=DRAFT), entry("rd", "real", who=DRAFT)]
    [row] = [line for line in one(run, entries).splitlines() if line.startswith("| p |")]
    # hits | real | unsure | false-alarm | without verdict
    assert "| 3 | 0 + 1 draft | 0 | 1 + 1 draft | 2 |" in row


def test_outside_checkout_hits_go_to_their_own_section():
    run = run_with(hit("/rel/include/x.hpp", 1, "ext"), hit("p/A.cc", 2, "mine"))
    text = one(run, [])
    body, rest = text[: text.index("## Outside coresoftware")], text[text.index("## Outside coresoftware") :]
    assert "x.hpp" not in body and "p/A.cc:2" in body
    assert rest.index("### p") < rest.index("x.hpp") and "outside coresoftware, waits for plan A" in rest
    assert "not done: 2 hits without a verdict" in text  # still unjudged until plan A


def test_writeup_same_text_from_findings():
    """Every section of the write-up, from a fixed run: the text the last-run "hits" format gave before findings
    (tests/data/writeup-golden.md, rendered by the code before the change)."""

    def note(file: str, line: int, message: str) -> dict:
        return {"file": file, "line": line, "col": 2, "message": message}

    deref = "Access to field 'x' results in a dereference of a null pointer (loaded from variable 'p')"
    run_p = {
        **run_with(
            hit(
                "p/A.cc",
                10,
                deref,
                paths=[
                    [
                        note("p/A.cc", 8, "'p' initialized to a null pointer value"),
                        note("p/A.cc", 10, "Access to field"),
                    ]
                ],
            ),  # fmt: skip
            hit("p/A.cc", 20, "twice"),
            hit("p/A.cc", 30, "twice"),
            hit(
                "p/A.cc",
                40,
                "Potential leak of memory pointed to by 'q' (line 38)",
                LEAK,
                paths=[[note("p/A.cc", 38, "Memory is allocated")], [note("/home/u/rel/x.h", 5, "Calling 'f'")]],
            ),  # fmt: skip
            *(hit("p/A.cc", 10 * i, m) for i, m in enumerate(["real one", "unsure one", "false one"], 5)),
            hit("p/A.cc", 80, "drafted false"),
            hit("p/A.cc", 90, "drafted real"),
            hit("p/B.cc", 5, "reworded new"),
            hit("/home/u/rel/include/x.h", 7, "outside hit"),
        ),
        "files": ["p/A.cc", "p/B.cc"],
        "not_built": ["p/C.cc"],
        "failed": ["p/B.cc"],
        "failed_built": ["p/B.cc"],
    }
    run_q = {**run_with(hit("q/A.cc", 3, "lonely")), "files": ["q/A.cc"]}

    def e(file: str, message: str, verdict: str, who: str = "Brent") -> Entry:
        return Entry(file, NULL, message, 1, verdict, f"why {message}", who, "2026-12-13")

    entries_p = [
        e("p/A.cc", "twice", "real"),
        e("p/A.cc", "real one", "real"),
        e("p/A.cc", "unsure one", "unsure"),
        e("p/A.cc", "false one", "false-alarm"),
        e("p/A.cc", "drafted false", "false-alarm", who=RULE),
        e("p/A.cc", "drafted real", "real", who=DRAFT),
        e("p/B.cc", "reworded old", "real"),
        e("p/Z.cc", "gone", "unsure"),
    ]
    packages = [
        ("p", run_p, entries_p),
        ("q", run_q, [e("q/A.cc", "lonely", "real")]),
        ("never", None, []),
        ("bad", {"unreadable": "last run unreadable (x): y"}, []),
    ]
    golden = Path(__file__).parent / "data" / "writeup-golden.md"
    assert render(packages, CASES_OK, BLIND, "/home/u") == golden.read_text(encoding="utf-8")
