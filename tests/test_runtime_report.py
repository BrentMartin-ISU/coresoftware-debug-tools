"""csdebug.runtime.report: UBSan and assertion reports to grouped findings, with the known noise counted apart.

The sample file has the real log's shape (frames, module+offset frames, unknown modules, the vptr check's memory
dump) with made-up paths: /x/co is the checkout, /x/install the pass's install prefix, /x/offline_main the release.
"""

from pathlib import Path

import pytest

from csdebug.clang_tidy import Note
from csdebug.runtime.report import Report, Roots, group, module_of, package_of, parse_ubsan, quiet

SAMPLE = (Path(__file__).parent / "data" / "ubsan-sample.txt").read_text()
TRACKRECO = "offline/packages/trackreco"
TRACKBASE = "offline/packages/trackbase"
JETBACKGROUND = "offline/packages/jetbackground"
ROOTS = Roots(
    checkout="/x/co",
    packages=[TRACKRECO, TRACKBASE, JETBACKGROUND],
    installed={"trackbase/TrkrDefs.h": TRACKBASE},
    sources={},
)
NULL_LOAD = """\
/x/co/offline/packages/trackreco/A.cc:12:5: runtime error: load of null pointer of type 'int'
    #0 0x4f1 in PHSimpleVertexFinder::process_event(PHCompositeNode*) /x/co/offline/packages/trackreco/A.cc:12:5
    #1 0x9a0 in Fun4AllServer::process_event() (/opt/lib/libfun4all.so+0x9a0)
"""
EIGEN = """\
/x/offline_main/include/eigen3/Eigen/src/Core/Block.h:120:5: runtime error: misaligned address 0x7ffd00001234 for type 'double', which requires 16 byte alignment
    #0 0x701 in Eigen::Block<Eigen::Matrix<double, 3, 3>, 3, 1, true>::Block() /x/offline_main/include/eigen3/Eigen/src/Core/Block.h:120
    #1 0x702 in Fun4AllServer::process_event() (/opt/lib/libfun4all.so+0x9a0)
"""


def _by_file(reports: list[Report]) -> dict[str, Report]:
    return {r.file.rsplit("/", 1)[1]: r for r in reports}


def test_parse_line_and_frames():
    (report,) = parse_ubsan(NULL_LOAD)
    assert (report.file, report.line, report.col) == ("/x/co/offline/packages/trackreco/A.cc", 12, 5)
    assert report.message == "load of null pointer of type 'int'"
    assert len(report.frames) == 2
    assert report.frames[0] == Note(
        "/x/co/offline/packages/trackreco/A.cc", 12, 5, "PHSimpleVertexFinder::process_event(PHCompositeNode*)"
    )
    assert report.frames[1].path == ""


def test_addresses_normalised():
    one = "/x/co/a/B.cc:3:1: runtime error: misaligned address 0x7ffd0001 for type 'double'\n"
    two = "/x/co/a/B.cc:3:1: runtime error: misaligned address 0x7ffd0abc for type 'double'\n"
    (a,), (b,) = parse_ubsan(one), parse_ubsan(two)
    assert a.message == b.message
    assert "0xADDR" in a.message


def test_loaded_garbage_value_normalised():
    # the value read from uninitialised or out-of-range memory changes run to run; the finding does not
    one = "/x/co/a/B.cc:3:1: runtime error: load of value 5, which is not a valid value for type 'bool'\n"
    two = "/x/co/a/B.cc:3:1: runtime error: load of value 190, which is not a valid value for type 'bool'\n"
    (a,), (b,) = parse_ubsan(one), parse_ubsan(two)
    assert a.message == b.message == "load of value N, which is not a valid value for type 'bool'"


def test_memory_dump_lines_skipped():
    reports = parse_ubsan(SAMPLE)
    downcast = next(r for r in reports if r.line == 41)
    assert downcast.message == "downcast of address 0xADDR which does not point to an object of type 'PHIODataNode'"
    assert [f.message for f in downcast.frames] == [
        "TrkrClusterIterationMap* findNode::getClass<TrkrClusterIterationMap>(PHCompositeNode*, std::string const&)",
        "TrackingIterationCounter::InitRun(PHCompositeNode*)",
    ]


def test_sample_parses_every_report():
    assert len(parse_ubsan(SAMPLE)) == 9


def test_unnamed_frame_kept():
    text = (
        "/x/gcc/include/c++/14.2.0/array:208:1: runtime error: libstdc++ assertion '__n < this->size()' failed in f\n"
        "    #0 0x7f01 in <null> (/x/install/lib/libjetbackground.so+0x1a2b3)\n"
        "    #1 0x7f02  (<unknown module>)\n"
        "    #2 0x7f03 in dlopen_doit (/usr/lib64/libc.so.6+0x878fb) (BuildId: 0123456789abcdef)\n"
    )
    (report,) = parse_ubsan(text)
    assert [f.path for f in report.frames] == ["", "", ""]
    assert report.frames[0].message == "<null> (/x/install/lib/libjetbackground.so+0x1a2b3)"
    assert report.frames[1].message == "(<unknown module>)"
    assert report.frames[2].message == "dlopen_doit (/usr/lib64/libc.so.6+0x878fb)"


def test_package_from_checkout_install_and_release():
    for path in (
        "/x/co/offline/packages/trackbase/TrkrDefs.h",
        "/x/install/include/trackbase/TrkrDefs.h",
        "/x/offline_main/include/trackbase/TrkrDefs.h",
    ):
        assert package_of(path, ROOTS) == TRACKBASE, path
    assert package_of("/cvmfs/x/include/eigen3/Eigen/src/Core/Block.h", ROOTS) is None
    assert package_of("/x/offline_main/include/trackbase/ActsGeometry.h", ROOTS) is None  # not a checked header
    assert package_of("/x/co/offline/packages/trackbase_historic/SvtxTrack.h", ROOTS) is None  # prefix of a name


def test_module_is_first_process_event_frame():
    frames = (
        Note("/x/a.h", 1, 0, "TrkrDefs::foo()"),
        Note("/x/b.cc", 2, 0, "PHSimpleVertexFinder::process_event(PHCompositeNode*)"),
        Note("", 0, 0, "Fun4AllServer::process_event() (/opt/lib/libfun4all.so+0x9a0)"),
    )
    assert module_of(frames) == "PHSimpleVertexFinder"
    assert module_of((Note("/x/a.h", 1, 0, "TrkrDefs::foo()"),)) == ""


def test_quiet_counts_the_canary_and_the_getclass_cast_apart():
    kept, counts = quiet(parse_ubsan(SAMPLE))
    assert counts == {"canary": 1, "phool getClass cast": 2}
    assert len(kept) == 6
    assert not any(r.file.endswith(("canary.cc", "getClass.h")) for r in kept)


def test_quiet_keeps_other_getclass_reports():
    text = "/x/offline_main/include/phool/getClass.h:29:5: runtime error: member call on null pointer of type 'PHDataNode'\n"
    kept, counts = quiet(parse_ubsan(text))
    assert len(kept) == 1
    assert not counts


def node_cast(message: str, note: str) -> str:
    return f"/x/co/offline/QA/A.cc:63:47: runtime error: {message}\n{note}\n    #0 0x1 in A::InitRun() /x/co/offline/QA/A.cc:63\n"


DOWNCAST = "downcast of address 0x0000aaaa0001 which does not point to an object of type '{}'"
MEMBER_CALL = "member call on address 0x0000aaaa0001 which does not point to an object of type '{}'"
IS = "0x0000aaaa0001: note: object is of type '{}'"


@pytest.mark.parametrize(
    ("message", "wanted", "real"),
    [
        (DOWNCAST, "PHIODataNode", "PHIODataNode<PHObject>"),
        (MEMBER_CALL, "PHDataNode", "PHIODataNode<PHObject>"),
        (DOWNCAST, "PHDataNode", "PHDataNode<SvtxAlignmentStateMap>"),
    ],
)
def test_quiet_counts_a_cast_between_node_types_in_any_file(message: str, wanted: str, real: str):
    kept, counts = quiet(parse_ubsan(node_cast(message.format(wanted), IS.format(real))))
    assert not kept
    assert counts == {"phool node cast": 1}


@pytest.mark.parametrize(
    ("message", "note"),
    [
        (DOWNCAST.format("PHIODataNode"), IS.format("PHDataNode<PHObject>")),  # it has no I/O members
        (DOWNCAST.format("PHIODataNode"), IS.format("PHCompositeNode")),  # a node, but it holds no data
        (DOWNCAST.format("PHDataNode"), IS.format("TpcRawHitContainerv3")),
        (DOWNCAST.format("SvtxTrack_v4"), IS.format("PHIODataNode<PHObject>")),
        (MEMBER_CALL.format("PHDataNode"), "0x0000aaaa0001: note: object has invalid vptr"),  # freed or garbage
        (MEMBER_CALL.format("PHDataNode"), ""),
        ("member call on null pointer of type 'PHDataNode'", ""),
    ],
)
def test_quiet_keeps_every_other_wrong_cast(message: str, note: str):
    kept, counts = quiet(parse_ubsan(node_cast(message, note)))
    assert len(kept) == 1
    assert not counts


def test_a_note_belongs_to_its_own_report():
    noted = node_cast(DOWNCAST.format("PHDataNode"), IS.format("PHDataNode<PHObject>"))
    kept, counts = quiet(parse_ubsan(noted + node_cast(DOWNCAST.format("PHDataNode"), "")))
    assert (len(kept), counts) == (1, {"phool node cast": 1})


def test_group_counts_repeats():
    (row,) = group(parse_ubsan(NULL_LOAD * 300), ROOTS, set())
    assert row.count == 300
    assert row.package == TRACKRECO
    assert row.finding.source == "runtime"
    assert row.finding.check == "ubsan"
    assert row.finding.file == "offline/packages/trackreco/A.cc"
    assert row.modules == ("PHSimpleVertexFinder",)


def test_group_keeps_every_line():
    # the same message at two lines of a file is one finding, so a verdict survives moved code; both lines are shown
    one = "/x/co/offline/packages/trackreco/A.cc:%d:3: runtime error: load of null pointer of type 'int'\n"
    (row,) = group(parse_ubsan(one % 90 + one % 12 + one % 90), ROOTS, set())
    assert (row.finding.line, row.count, row.lines) == (90, 3, (12, 90))
    assert row.to_json() == {"count": 3, "modules": [], "suspect": False, "lines": [12, 90]}


def test_outside_row():
    (row,) = group(parse_ubsan(EIGEN), ROOTS, set())
    assert row.package is None
    assert row.finding.file == "/x/offline_main/include/eigen3/Eigen/src/Core/Block.h"


def test_suspect_marked():
    (row,) = group(parse_ubsan(NULL_LOAD), ROOTS, {TRACKRECO})
    assert row.suspect is True


def test_assertion_placed_at_package_frame():
    reports = _by_file(parse_ubsan(SAMPLE))
    (row,) = group([reports["array"]], ROOTS, set())
    assert row.package == JETBACKGROUND
    assert (row.finding.file, row.finding.line) == ("offline/packages/jetbackground/StreakSidebandFilter.cc", 102)
    assert row.finding.check == "assert"
    assert row.finding.message.startswith("libstdc++ assertion '__n < this->size()'")
    assert row.modules == ("BeamBackgroundFilterAndQA",)
    assert row.finding.evidence[0][0].path == "/x/gcc/include/c++/14.2.0/array"  # where it was reported is kept


def test_report_in_an_unchecked_header_placed_at_its_package_caller():
    reports = _by_file(parse_ubsan(SAMPLE))
    (row,) = group([reports["ActsGeometry.h"]], ROOTS, set())
    assert row.package == TRACKRECO
    assert (row.finding.file, row.finding.line) == ("offline/packages/trackreco/ActsPropagator.cc", 109)
    assert row.finding.check == "ubsan"
    assert row.modules == ("PHActsVertexPropagator",)


def test_sample_end_to_end():
    kept, _ = quiet(parse_ubsan(SAMPLE))
    rows = group(kept, ROOTS, set())
    assert [(r.package, r.finding.file.rsplit("/", 1)[1], r.finding.line, r.finding.check) for r in rows] == [
        (JETBACKGROUND, "StreakSidebandFilter.cc", 102, "assert"),
        (JETBACKGROUND, "StreakSidebandFilter.cc", 212, "ubsan"),
        (TRACKBASE, "TrkrDefs.h", 30, "ubsan"),
        (TRACKRECO, "A.cc", 12, "ubsan"),
        (TRACKRECO, "ActsPropagator.cc", 109, "ubsan"),
        (None, "Block.h", 120, "ubsan"),
    ]
    assert rows[2].finding.file == "offline/packages/trackbase/TrkrDefs.h"


FLAT = Roots(checkout="/x/co", packages=[TRACKBASE], installed={"Top.h": TRACKBASE}, sources={})


def test_flat_installed_header():
    # include_HEADERS = Top.h installs straight into include/
    for path in ("/x/install/include/Top.h", "/x/offline_main/include/Top.h"):
        assert package_of(path, FLAT) == TRACKBASE, path
    text = "/x/install/include/Top.h:7:3: runtime error: load of null pointer of type 'int'\n"
    (row,) = group(parse_ubsan(text), FLAT, set())
    assert (row.package, row.finding.file) == (TRACKBASE, f"{TRACKBASE}/Top.h")
    assert package_of("/x/offline_main/include/eigen3/Top.h", FLAT) is None  # more parts after include/
    assert package_of("/x/include/other/include/Top.h", FLAT) == TRACKBASE  # the last include/ wins


def test_header_installed_from_a_subfolder_maps_to_its_own_file():
    # pkginclude_HEADERS = detail/Top.h lives at <package>/detail/Top.h, not <package>/Top.h
    roots = Roots(
        "/x/co",
        [TRACKBASE],
        {"trackbase/Top.h": TRACKBASE, "Flat.h": TRACKBASE},
        {"trackbase/Top.h": f"{TRACKBASE}/detail/Top.h"},
    )
    text = "/x/install/include/trackbase/Top.h:7:3: runtime error: load of null pointer of type 'int'\n"
    (row,) = group(parse_ubsan(text), roots, set())
    assert row.finding.file == f"{TRACKBASE}/detail/Top.h"
    flat = "/x/install/include/Flat.h:7:3: runtime error: load of null pointer of type 'int'\n"
    (row,) = group(parse_ubsan(flat), roots, set())  # no source known: today's guess
    assert row.finding.file == f"{TRACKBASE}/Flat.h"
