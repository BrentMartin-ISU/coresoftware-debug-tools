"""csdebug/audit.py: verdicts per analyzer hit, matched against a package's last sweep run."""

import json
from collections import Counter

import pytest

from csdebug import audit
from csdebug.audit import DRAFT, Entry, load, match, stub_text

NULL = "clang-analyzer-core.NullDereference"
K = ("static", "p/A.cc", NULL, "m")


def fd(file: str, check: str, message: str) -> dict:
    """One static finding as a last-run file holds it."""
    return {"source": "static", "file": file, "line": 1, "col": 1, "check": check, "message": message, "evidence": []}


def last_run_text(*findings: dict) -> str:
    return json.dumps({"version": 1, "findings": list(findings)})


def e(file="p/A.cc", check=NULL, message="m", count=1, verdict="false-alarm", who="Brent") -> Entry:
    return Entry(file, check, message, count, verdict, "a reason", who, "2026-12-13")


def test_judged_when_count_covers():
    entry = e(count=2)
    m = match([entry], Counter({K: 2}))
    assert m.judged == {K: entry}
    assert not (m.recheck or m.unjudged or m.drafts or m.carried or m.orphans)


def test_count_growth_needs_recheck():
    entry = e(count=1)
    m = match([entry], Counter({K: 2}))
    assert m.recheck == {K: (entry, 2)} and not m.judged


def test_unjudged_and_stub_verdict():
    assert match([], Counter({K: 1})).unjudged == Counter({K: 1})
    m = match([e(verdict="", who="")], Counter({K: 1}))
    assert m.unjudged == Counter({K: 1}) and not m.orphans


def test_draft_is_not_judged():
    entry = e(who=DRAFT)
    m = match([entry], Counter({K: 1}))
    assert m.drafts == {K: entry} and not m.judged


def test_orphan_listed():
    entry = e(file="p/Gone.cc")
    assert match([entry], Counter({K: 1})).orphans == [entry]


def test_not_carried_across_checks():
    entry = e(message="old")
    other = ("static", "p/A.cc", "clang-analyzer-unix.Malloc", "new")
    m = match([entry], Counter({other: 1}))
    assert m.orphans == [entry] and not m.carried


def test_carried_when_one_candidate():
    entry = e(message="old")
    new = ("static", "p/A.cc", NULL, "new")
    m = match([entry], Counter({new: 1}))
    assert m.carried == {new: entry} and not m.orphans and not m.unjudged


def test_not_carried_when_two_candidates():
    entry = e(message="old")
    hits = Counter({("static", "p/A.cc", NULL, "new 1"): 1, ("static", "p/A.cc", NULL, "new 2"): 1})
    m = match([entry], hits)
    assert m.orphans == [entry] and m.unjudged == hits and not m.carried


GOOD = 'file = "p/A.cc"\ncheck = "c"\nmessage = "m1"\ncount = 1\nverdict = "real"\nreason = "r"\nwho = "B"\ndate = "2026-12-13"\n'


@pytest.mark.parametrize(
    "second",
    [
        GOOD.replace("m1", "m2").replace('"real"', '"flase-alarm"'),
        GOOD.replace("m1", "m2").replace('reason = "r"\n', ""),
        GOOD.replace("m1", "m2").replace("count = 1", "count = 0"),
        GOOD.replace("m1", "m2").replace("count = 1", "count = true"),
        GOOD,  # the same key twice
        GOOD.replace("m1", "m2") + 'verdcit = "real"\n',
    ],
)
def test_bad_entries_rejected(tmp_path, second):
    path = tmp_path / "pkg.toml"
    path.write_text(f"[[hit]]\n{GOOD}\n[[hit]]\n{second}", encoding="utf-8")
    with pytest.raises(RuntimeError, match=r"pkg\.toml: entry 2"):
        load(path)


def test_old_audit_file_loads(tmp_path):
    """Audit files from before findings have no source field: they load unchanged, as static."""
    path = tmp_path / "pkg.toml"
    path.write_text(f'[[hit]]\n{GOOD}\n[[hit]]\n{GOOD.replace("m1", "m2")}source = "runtime"\n', encoding="utf-8")
    old, new = load(path)
    assert old.key == ("static", "p/A.cc", "c", "m1") and old.source == "static"
    assert new.key == ("runtime", "p/A.cc", "c", "m2")


def test_missing_audit_is_empty(tmp_path):
    assert load(tmp_path / "none.toml") == []


def test_not_toml_names_the_file(tmp_path):
    path = tmp_path / "pkg.toml"
    path.write_text("[[hit]\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match=r"pkg\.toml"):
        load(path)


def test_stub_round_trips(tmp_path):
    key = ("static", "p/A.cc", NULL, 'say "hi" \\ there')
    path = tmp_path / "pkg.toml"
    path.write_text(stub_text(Counter({key: 3}).items(), "2026-12-13"), encoding="utf-8")
    [entry] = load(path)
    assert entry.key == key and entry.count == 3 and entry.verdict == "" and entry.date == "2026-12-13"


def test_stub_cli_appends_only_missing(tmp_path, monkeypatch):
    (tmp_path / ".clang-tidy").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(audit.sweep.compile_commands, "out_dir", lambda repo: tmp_path / "out")
    target = tmp_path / "audit" / "pkg.toml"
    monkeypatch.setattr(audit, "audit_path", lambda package: target)
    last = audit.sweep.last_run(audit.sweep.baseline_path(tmp_path, "pkg"))
    last.parent.mkdir(parents=True)
    last.write_text(last_run_text(fd("pkg/A.cc", NULL, "m1"), fd("pkg/A.cc", NULL, "m2")), encoding="utf-8")
    old = stub_text([(("static", "pkg/A.cc", NULL, "m1"), 1)], "2026-12-01")
    target.parent.mkdir(parents=True)
    target.write_text(old, encoding="utf-8")
    assert audit.main(["--stub", "pkg"]) == 0
    text = target.read_text(encoding="utf-8")
    assert text.startswith(old) and text.count("[[hit]]") == 2 and '"m2"' in text[len(old) :]


def run_with(hit_keys=(K,), **over) -> dict:
    findings = [fd(f, c, msg) for _, f, c, msg in hit_keys]
    return {"version": 1, "failed_built": [], "release": "r", "findings": findings, **over}


CASES_OK = {"ok": True, "release": "r", "failed": []}


def test_done_when_everything_holds():
    run_ = run_with()
    assert audit.done_reasons(run_, CASES_OK, match([e()], audit.hits(run_))) == []


def test_old_last_run_not_done():
    run_ = run_with()
    del run_["failed_built"]
    reasons = audit.done_reasons(run_, CASES_OK, match([e()], audit.hits(run_)))
    assert reasons[0].startswith("rerun the sweep")


@pytest.mark.parametrize(
    ("run_over", "cases_result", "entries", "reason"),
    [
        ({"failed_built": ["p/A.cc"]}, CASES_OK, [e()], "1 built files failed to compile"),
        ({}, None, [e()], "cases never run"),
        ({}, {"ok": False, "release": "r", "failed": ["uaf"]}, [e()], "cases failed: uaf"),
        ({}, {"ok": True, "release": "q", "failed": []}, [e()], "cases ran on q, the sweep on r"),
        ({}, CASES_OK, [], "1 hits without a verdict"),
        ({}, CASES_OK, [e(), e(file="p/Gone.cc")], "1 verdicts match no hit"),
    ],
)
def test_each_reason(run_over, cases_result, entries, reason):
    run_ = run_with(**run_over)
    assert reason in audit.done_reasons(run_, cases_result, match(entries, audit.hits(run_)))


def test_stub_skips_a_carried_hit(tmp_path, monkeypatch):
    # after an LLVM upgrade rewords a message, --stub must not add an entry that turns the carry into an orphan
    (tmp_path / ".clang-tidy").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(audit.sweep.compile_commands, "out_dir", lambda repo: tmp_path / "out")
    target = tmp_path / "audit" / "pkg.toml"
    monkeypatch.setattr(audit, "audit_path", lambda package: target)
    last = audit.sweep.last_run(audit.sweep.baseline_path(tmp_path, "pkg"))
    last.parent.mkdir(parents=True)
    last.write_text(last_run_text(fd("pkg/A.cc", NULL, "new")), encoding="utf-8")
    old = stub_text([(("static", "pkg/A.cc", NULL, "old"), 1)], "d").replace('verdict = ""', 'verdict = "real"')
    target.parent.mkdir(parents=True)
    target.write_bytes(old.replace('reason = ""', 'reason = "r"').replace('who = ""', 'who = "B"').encode())
    assert audit.main(["--stub", "pkg"]) == 0
    assert target.read_text(encoding="utf-8").count("[[hit]]") == 1


VCALL = "clang-analyzer-optin.cplusplus.VirtualCall"


def vhit(cls: str, method: str, when: str = "destruction", file: str = "p/A.cc") -> dict:
    message = f"Call to virtual method '{cls}::{method}' during {when} bypasses virtual dispatch"
    return fd(file, VCALL, message)


def runs(*findings: dict) -> dict:
    return {"version": 1, "findings": list(findings)}


def test_rule_draft_is_not_judged():
    entry = e(who="rule (draft)")
    assert match([entry], Counter({K: 1})).drafts == {K: entry}


def test_rule_dead_store_and_float_counter(tmp_path):
    run_ = {"version": 1, "findings": [fd("p/A.cc", "clang-analyzer-deadcode.DeadStores", "Value stored"),
                                       fd("p/A.cc", "clang-analyzer-security.FloatLoopCounter", "float")]}  # fmt: skip
    drafts = audit.rule_drafts(run_, audit.class_index(tmp_path))
    assert {v for v, _ in drafts.values()} == {"false-alarm"}
    assert all("not a bug" in why for _, why in drafts.values())


def test_rule_virtual_call_without_subclass(tmp_path):
    (tmp_path / "A.h").write_text("class A : public PHObject\n{\n  virtual void Reset();\n};\n", encoding="utf-8")
    [(verdict, why)] = audit.rule_drafts(runs(vhit("A", "Reset")), audit.class_index(tmp_path)).values()
    assert verdict == "false-alarm" and "no class derives from A" in why


def test_rule_virtual_call_overridden_below_is_unsure(tmp_path):
    (tmp_path / "A.h").write_text("class A\n{\n  virtual void Reset();\n};\n", encoding="utf-8")
    (tmp_path / "B.h").write_text("class B : public A\n{\n  int x;\n};\n", encoding="utf-8")
    (tmp_path / "C.h").write_text("class C final : public B\n{\n  void Reset() override;\n};\n", encoding="utf-8")
    [(verdict, why)] = audit.rule_drafts(runs(vhit("A", "Reset")), audit.class_index(tmp_path)).values()
    assert verdict == "unsure" and "C" in why


def test_rule_virtual_call_subclass_without_override(tmp_path):
    (tmp_path / "A.h").write_text("class A\n{\n  virtual void Reset();\n};\n", encoding="utf-8")
    (tmp_path / "B.h").write_text("class B : public A\n{\n  void Other();\n};\n", encoding="utf-8")
    [(verdict, why)] = audit.rule_drafts(runs(vhit("A", "Reset")), audit.class_index(tmp_path)).values()
    assert verdict == "false-alarm" and "B" in why


def test_rules_skip_other_hits_and_outside_files(tmp_path):
    other = {**vhit("A", "R"), "check": NULL, "message": "null"}
    outside = vhit("Acts::X", "f", file="/cvmfs/r/include/Acts/X.hpp")
    assert audit.rule_drafts(runs(other, outside), audit.class_index(tmp_path)) == {}


def test_rules_cli_appends_only_missing(tmp_path, monkeypatch):
    (tmp_path / ".clang-tidy").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(audit.sweep.compile_commands, "out_dir", lambda repo: tmp_path / "out")
    target = tmp_path / "audit" / "pkg.toml"
    monkeypatch.setattr(audit, "audit_path", lambda package: target)
    monkeypatch.setattr(audit.sweep, "packages", lambda repo: ["pkg"])
    dead = {**vhit("A", "R", file="pkg/A.cc"), "check": "clang-analyzer-deadcode.DeadStores", "message": "Value"}
    last = audit.sweep.last_run(audit.sweep.baseline_path(tmp_path, "pkg"))
    last.parent.mkdir(parents=True)
    last.write_text(
        last_run_text(vhit("A", "Reset", file="pkg/A.cc"), dead, {**dead, "check": NULL, "message": "null"})
    )
    old = stub_text([(("static", "pkg/A.cc", "clang-analyzer-deadcode.DeadStores", "Value"), 1)], "2026-12-01")
    target.parent.mkdir(parents=True)
    target.write_text(old, encoding="utf-8")
    assert audit.main(["--rules"]) == 0
    text = target.read_text(encoding="utf-8")
    assert text.startswith(old) and text.count("[[hit]]") == 2 and 'who = "rule (draft)"' in text
    assert [x.verdict for x in load(target)] == ["", "false-alarm"]  # the stub stays; the null hit is not a rule's


def test_rules_skip_a_carried_hit(tmp_path, monkeypatch):
    # as --stub: a rule draft for a reworded message would turn Brent's carried verdict into an orphan
    (tmp_path / ".clang-tidy").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(audit.sweep.compile_commands, "out_dir", lambda repo: tmp_path / "out")
    target = tmp_path / "audit" / "pkg.toml"
    monkeypatch.setattr(audit, "audit_path", lambda package: target)
    dead = "clang-analyzer-deadcode.DeadStores"
    last = audit.sweep.last_run(audit.sweep.baseline_path(tmp_path, "pkg"))
    last.parent.mkdir(parents=True)
    last.write_text(last_run_text(fd("pkg/A.cc", dead, "Value stored, reworded")), encoding="utf-8")
    old = stub_text([(("static", "pkg/A.cc", dead, "Value stored"), 1)], "d").replace(
        'verdict = ""', 'verdict = "real"'
    )
    target.parent.mkdir(parents=True)
    target.write_bytes(old.replace('reason = ""', 'reason = "r"').replace('who = ""', 'who = "B"').encode())
    assert audit.main(["--rules", "pkg"]) == 0
    assert target.read_text(encoding="utf-8").count("[[hit]]") == 1


def test_match_looks_only_at_its_source():
    runtime = Entry("p/A.cc", "ubsan", "m", 1, "real", "a reason", "Brent", "2026-12-17", source="runtime")
    judged = e()
    m = match([runtime, judged], Counter({K: 1}))
    assert m.judged == {K: judged} and not m.orphans
    assert match([runtime], Counter(), source="runtime").orphans == [runtime]
    assert match([e()], Counter()).orphans == [e()]  # a static entry with no hit still is one
