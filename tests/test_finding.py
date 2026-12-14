"""csdebug/finding.py: the one record every source writes (static now; runtime, mining, physics later)."""

import json

import pytest

from csdebug.clang_tidy import Note
from csdebug.finding import Finding, from_json, to_json

NULL = "clang-analyzer-core.NullDereference"


def finding(line: int = 10, message: str = "Potential leak (line 8)", **over) -> Finding:
    path = (Note("p/A.cc", 8, 2, "Memory is allocated"), Note("/rel/x.h", 5, 1, "Calling 'f'"))
    fields = {"source": "static", "file": "p/A.cc", "line": line, "col": 3, "check": NULL, "message": message}
    return Finding(**{**fields, "evidence": (path,), **over})


def test_round_trip():
    findings = [finding(), finding(line=20, evidence=()), finding(source="runtime", file="/abs/y.h")]
    data = json.loads(json.dumps(to_json(findings)))  # through real JSON text, as the files are
    assert data["version"] == 1 and len(data["findings"]) == 3
    assert from_json(data) == findings


def test_key_normalises_line_numbers():
    a, b = finding(line=10, message="leak (line 8)"), finding(line=40, message="leak (line 38)")
    assert a.key == b.key == ("static", "p/A.cc", NULL, "leak (line N)")
    assert finding(source="runtime").key != finding().key  # a source's findings never merge with another's


@pytest.mark.parametrize(
    "data",
    [
        {"version": 2, "findings": []},
        {"version": 1, "hits": []},  # the last-run format before findings
        {"version": 1, "findings": [{"file": "a"}]},
        {"version": 1, "findings": [{**to_json([finding()])["findings"][0], "line": "10"}]},
    ],
)
def test_bad_data_is_a_value_error(data):
    with pytest.raises(ValueError):
        from_json(data)
