"""csdebug/full/table.py: chains/full/macros.toml, a macro's parameters, the argument text and the refusals.
The macro text is written by hand."""

from pathlib import Path

import pytest

from csdebug.full import table

TEXT = """int Fun4All_X(  // comment, with a comma
    const int nEvents = 1,
    const std::string &fname = "a,b(.root",
    std::vector<int> v = {1, 2},
    const std::string &out = "o.root")
{ Fun4AllServer *se; }"""
COMMITTED = Path(__file__).parents[1] / "chains" / "full" / "macros.toml"
COMMIT = "a" * 40


def macro(**kw):
    fields = {"path": "d/Fun4All_X.C", "args": {}, "input": None, "events": 5, "hours": 2.0, "memory_mib": 8192}
    fields |= {"lists": {}, "main": False, "reviewed": "", "skip": ""}
    return table.Macro(**fields | kw)


def params(text=TEXT, name="Fun4All_X"):
    found = table.parameters(text, name)
    assert found is not None
    return found


def test_parameters():
    expected = [("nEvents", "1"), ("fname", '"a,b(.root"'), ("v", "{1, 2}"), ("out", '"o.root"')]
    assert params() == expected
    assert table.parameters(TEXT, "Other") is None


def test_parameters_takes_the_definition():
    text = """// void F(int commented = 1) {}
    void F(int declared);
    void G() { if (F(2)) { } F(3); }
    /* F(4) { */ const char *s = "F(5) {";
    void F(int real = 6) /* why */
    {
    }"""
    assert table.parameters(text, "F") == [("real", "6")]
    assert table.parameters("void F(int a);\nvoid G() { F(1); }", "F") is None
    assert table.parameters("void F() {}", "F") == []
    assert table.parameters("void F(void) {}", "F") == []


def test_parameters_hard_defaults():
    text = """void F(
    const std::string &url = "root://host//a.root",  // the "//" above is part of the string
    char c = ',', char q = '\\'', const std::string &e = "a\\",b",
    std::map<int, std::pair<int, int>> m = std::map<int, std::pair<int, int>>(),
    int shift = 1 << 3, bool less = kA<kB, int more = 8 >> 1,
    const char *names[] = {"a", "b"},
    int /* , */ last = f(1, a[2, 3]) /* ) */,
    int none) {}"""
    assert table.parameters(text, "F") == [
        ("url", '"root://host//a.root"'),
        ("c", "','"),
        ("q", "'\\''"),
        ("e", '"a\\",b"'),
        ("m", "std::map<int, std::pair<int, int>>()"),
        ("shift", "1 << 3"),
        ("less", "kA<kB"),
        ("more", "8 >> 1"),
        ("names", '{"a", "b"}'),
        ("last", "f(1, a[2, 3])"),
        ("none", None),
    ]


def test_parameters_without_a_name():
    text = """void F(const int /*run*/ = 5, const std::string & /*dir*/ = "/.", std::string = "", unsigned int = 0,
    MyType value = {}) {}"""
    expected = [("", "5"), ("", '"/."'), ("", '""'), ("", "0"), ("value", "{}")]
    assert table.parameters(text, "F") == expected


def test_parameters_multi_line_default():
    text = "void F(std::vector<int> v = {1,  // one, two\n        2}) {}"
    assert table.parameters(text, "F") == [("v", "{1, 2}")]


def test_arguments_fill_the_gap():
    m = macro(args={"nEvents": "{events}", "out": 'q"\\.root'}, events=100)
    assert table.arguments(m, params(), {})[0] == r'100, "a,b(.root", {1, 2}, "q\"\\.root"'


def test_arguments_stop_at_the_last_named():
    assert table.arguments(macro(args={"nEvents": 7}), params(), {}) == ("7", {})
    assert table.arguments(macro(), params(), {}) == ("", {})


def test_arguments_values():
    text = "void F(bool a, bool b, int c, double d, std::string e) {}"
    m = macro(args={"a": True, "b": False, "c": -3, "d": 0.5, "e": "plain {x}"})
    assert table.arguments(m, params(text, "F"), {})[0] == 'true, false, -3, 0.5, "plain {x}"'


@pytest.mark.parametrize("args", [{"gone": 1}, {"b": 1}])
def test_arguments_refuses(args):
    # an unknown name; a parameter before the last named one with neither value nor default
    with pytest.raises(ValueError):
        table.arguments(macro(args=args), params("void F(int a, int b) {}", "F"), {})


def test_file_and_list():
    m = macro(args={"fname": "{file:T}"})
    assert table.arguments(m, params(), {"T": ['/p/a".root']}) == (r'1, "/p/a\".root"', {})
    for files in ({"T": ["/a", "/b"]}, {"T": []}, {}):
        with pytest.raises(ValueError, match="T"):
            table.arguments(m, params(), files)
    m = macro(args={"fname": "{list:T}"}, lists={"gl1daq.list": "GL1"})
    text, lists = table.arguments(m, params(), {"T": ["/a", "/b"], "GL1": ["/g"]})
    assert text == '1, "T.list"'
    assert lists == {"T.list": ["/a", "/b"], "gl1daq.list": ["/g"]}
    m = macro(args={"fname": "{list:raw:GL1}"})
    assert table.arguments(m, params(), {"raw:GL1": ["/g"]}) == ('1, "raw_GL1.list"', {"raw_GL1.list": ["/g"]})
    m = macro(args={"fname": "{list:raw:tpc/ebdc00_0}"})
    assert table.arguments(m, params(), {"raw:tpc/ebdc00_0": ["/t"]})[1] == {"raw_tpc_ebdc00_0.list": ["/t"]}


ALL = {"nEvents": "{events}"}


@pytest.mark.parametrize(
    ("kw", "text", "cause"),
    [
        ({"args": ALL | {"gone": 1}}, TEXT, "gone"),
        ({"args": ALL}, "void Fun4All_X(int nEvents, int other) {}", "other"),
        ({"args": ALL, "events": 0}, TEXT, "events"),
        ({"args": {}}, TEXT, "{events}"),
        ({"args": ALL, "events": None}, TEXT, "{events}"),
        ({"args": ALL}, "void Other(int nEvents) {}", "Fun4All_X"),
        ({"args": ALL}, TEXT + 'void g() { system("ls"); }', "system"),
        ({"args": ALL}, TEXT + 'void g() { gSystem->Exec("ls"); }', "gSystem->Exec"),
        ({"args": ALL}, TEXT + 'void g() { popen("ls", "r"); }', "popen"),
        ({"args": ALL}, TEXT + 'void g() { gSystem->mkdir("d"); }', "mkdir"),
        ({"args": ALL}, 'void Fun4All_X(int nEvents = 1, const char *dir = "/shared/out") {}', "dir"),
        ({"skip": "needs cosmics"}, TEXT, "needs cosmics"),
    ],
)
def test_problem(kw, text, cause):
    assert cause in table.problem(macro(**kw), text)


def test_problem_absolute_path_inside_a_default():
    text = 'void Fun4All_X(int n = 1, std::string out = std::string("/shared/x")) { }'
    assert "absolute path" in table.problem(macro(args={"n": "{events}"}, events=5), text)


@pytest.mark.parametrize("limit", ["hours = 0", "hours = -1.5", "hours = nan", "memory_mib = 0"])
def test_load_table_refuses_no_limit(tmp_path, limit):
    path = tmp_path / "macros.toml"
    path.write_text(f'commit = "{"a" * 40}"\n[[macro]]\npath = "a/M.C"\n{limit}\n')
    with pytest.raises(ValueError, match="must be above 0"):
        table.load_table(path)


def test_problem_none():
    assert table.problem(macro(args=ALL), TEXT) == ""
    assert table.problem(macro(events=None), TEXT) == ""
    shell = TEXT + 'void g() { system("ls"); }'
    assert table.problem(macro(args=ALL, reviewed="only lists"), shell) == ""
    folder = 'void Fun4All_X(int nEvents = 1, const char *dir = "/shared/out") {}'
    assert table.problem(macro(args=ALL | {"dir": "."}), folder) == ""
    assert table.problem(macro(args=ALL, reviewed="read only"), folder) == ""


def test_writes_outside():
    text = """// system("a")
    /* popen("b") */
    const char *s = "mkdir(";
    void f() { ecosystem(); mysystem (1); }"""
    assert table.writes_outside(text) == []
    text = 'std::system ("a"); gSystem -> Exec("b"); popen("c"); mkdir("d", 0); fs::mkdir("e");'
    assert table.writes_outside(text) == ["system", "gSystem->Exec", "popen", "mkdir"]


def load(tmp_path, entries, head=None):
    head = head or f'commit = "{COMMIT}"\n[runs.pp]\nnumber = 1\ntags = {{ DST_A = "v1" }}\n'
    path = tmp_path / "macros.toml"
    path.write_text(head + entries)
    return table.load_table(path)


ENTRY = '[[macro]]\npath = "d/M.C"\n'


def test_load_table(tmp_path):
    other = '[[macro]]\npath = "d/N.C"\ninput = "pp"\nevents = "macro"\nhours = 3\nmemory_mib = 100\nmain = true\n'
    other += 'args = { a = "{file:DST_A}", b = "{list:raw:GL1}" }\nlists = { "x.list" = "DST_A" }\nreviewed = "r"\n'
    t = load(tmp_path, ENTRY + other + '[[macro]]\npath = "d/S.C"\nskip = "why"\n')
    assert t.commit == COMMIT
    assert t.runs == {"pp": table.Run(1, {"DST_A": "v1"})}
    assert t.macros["d/M.C"] == macro(path="d/M.C")
    args = {"a": "{file:DST_A}", "b": "{list:raw:GL1}"}
    expected = macro(path="d/N.C", args=args, input="pp", events=None, hours=3, memory_mib=100, main=True)
    assert t.macros["d/N.C"] == table.Macro(**vars(expected) | {"lists": {"x.list": "DST_A"}, "reviewed": "r"})
    assert t.macros["d/S.C"].skip == "why"
    assert load(tmp_path, ENTRY + 'input = "pp"\n').macros["d/M.C"].events == 100


@pytest.mark.parametrize(
    ("entries", "cause"),
    [
        ("color = 1\n" + ENTRY, "color"),
        (ENTRY + "color = 1\n", "color"),
        (ENTRY + ENTRY, "twice"),
        (ENTRY + 'input = "auau"\n', "auau"),
        (ENTRY + 'events = "all"\n', "events"),
        (ENTRY + "events = true\n", "events"),
        (ENTRY + 'hours = "2"\n', "hours"),
        (ENTRY + "memory_mib = 1.5\n", "memory_mib"),
        (ENTRY + "main = 1\n", "main"),
        (ENTRY + "args = 1\n", "args"),
        (ENTRY + "args = { a = [1] }\n", "a"),
        (ENTRY + "args = { a = inf }\n", "a"),
        (ENTRY + 'args = { a = "x\\ny" }\n', "control"),
        (ENTRY + 'input = "pp"\nargs = { a = "x{events}" }\n', "inside"),
        (ENTRY + 'input = "pp"\nargs = { a = "{file:DST_A}.bak" }\n', "inside"),
        (ENTRY + 'input = "pp"\nargs = { a = "{file:a/b}" }\n', "inside"),
        (ENTRY + 'input = "pp"\nargs = { a = "{file:DST_B}" }\n', "DST_B"),
        (ENTRY + 'input = "pp"\nlists = { "x.list" = "DST_B" }\n', "DST_B"),
        (ENTRY + 'input = "pp"\nlists = { "x.list" = "a b" }\n', "a b"),
        (ENTRY + 'input = "pp"\nlists = { "d/x.list" = "DST_A" }\n', "d/x.list"),
        (ENTRY + 'args = { a = "{list:DST_A}" }\n', "input"),
        (ENTRY + 'lists = { "x.list" = "raw:GL1" }\n', "input"),
        ('[[macro]]\npath = "/d/M.C"\n', "/d/M.C"),
        ('[[macro]]\npath = "d/../M.C"\n', "d/../M.C"),
        ("[[macro]]\nskip = 'x'\n", "path"),
        ("[[macro]\n", "line"),
    ],
)
def test_load_table_refuses(tmp_path, entries, cause):
    head = f'commit = "{COMMIT}"\n[runs.pp]\nnumber = 1\ntags = {{ DST_A = "v1" }}\n'
    if entries.startswith("color"):
        head, entries = "color = 1\n" + head, ENTRY
    with pytest.raises(ValueError) as e:
        load(tmp_path, entries, head)
    assert str(tmp_path / "macros.toml") in str(e.value)
    assert cause in str(e.value).replace(str(tmp_path), "")
    assert "\n" not in str(e.value)


@pytest.mark.parametrize(
    "head",
    [
        "",
        'commit = "ecc82ee"\n',
        f'commit = "{COMMIT}"\n[runs.pp]\n',
        f'commit = "{COMMIT}"\n[runs.pp]\nnumber = "1"\n',
        f'commit = "{COMMIT}"\n[runs.pp]\nnumber = 1\ncolor = 2\n',
        f'commit = "{COMMIT}"\n[runs.pp]\nnumber = 1\ntags = {{ DST_A = 2 }}\n',
    ],
)
def test_load_table_refuses_the_head(tmp_path, head):
    with pytest.raises(ValueError, match=r"macros\.toml: "):
        load(tmp_path, "", head or "\n")


def test_load_table_missing_file(tmp_path):
    with pytest.raises(ValueError, match="none.toml"):
        table.load_table(tmp_path / "none.toml")


def test_the_committed_table_loads():
    t = table.load_table(COMMITTED)
    assert t.commit == "ecc82eed0b922809b516ab396b2e38a2d7ecaf77"
    assert {name: run.number for name, run in t.runs.items()} == {
        "pp": 79513,
        "auau": 75391,
        "auau-triggered": 68114,
        "raw": 79983,
    }
    assert [path.rsplit("/", 1)[-1] for path, m in t.macros.items() if m.main] == [
        "Fun4All_JetSkimmedProductionYear3.C",
        "Fun4All_G4_sPHENIX.C",
    ]
    assert "spin database" in t.macros["SpinProduction/Fun4All_xingshift.C"].skip  # running it writes there
    jets = t.macros["JetProduction/Fun4All_JetSkimmedProductionYear3.C"]
    assert (jets.input, jets.events) == ("auau", 100)
    simulation = t.macros["detectors/sPHENIX/Fun4All_G4_sPHENIX.C"]
    assert (simulation.input, simulation.events) == (None, 5)


def test_runnable(tmp_path):
    for name, text in {
        "b/B.C": "Fun4AllServer",
        "a/x/A.C": "Fun4AllServer",
        "common/C.C": "Fun4AllServer",
        "a/D.C": "nothing",
        "a/E.h": "Fun4AllServer",
    }.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    assert table.runnable(tmp_path) == ["a/x/A.C", "b/B.C"]
