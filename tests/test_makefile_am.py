"""csdebug/makefile_am.py: a package's compile flags and built files, read from its Makefile.am."""

from pathlib import Path

import pytest

from csdebug.makefile_am import cppflags, finds, is_built

CORESOFTWARE = Path(__file__).resolve().parent.parent.parent / "coresoftware"
STACK = {v: f"/{v.lower()}" for v in ("OFFLINE_MAIN", "ROOTSYS", "OPT_SPHENIX", "G4_MAIN", "XERCESCROOT", "XERCESROOT")}


def test_defines_and_known_includes():
    text = "AM_CPPFLAGS = -I$(includedir) -isystem$(OFFLINE_MAIN)/include -DRAVE -DRaveDllExport=\n"
    assert cppflags(text, {"OFFLINE_MAIN": "/o"}) == (["-isystem/o/include", "-DRAVE", "-DRaveDllExport="], [])


def test_braces_and_split_isystem():
    text = "AM_CPPFLAGS = -I${G4_MAIN}/include -isystem $(XERCESCROOT)/include\n"
    assert cppflags(text, {"G4_MAIN": "/g", "XERCESCROOT": "/x"}) == (["-I/g/include", "-isystem/x/include"], [])


def test_root_config_and_srcdir_skipped():
    assert cppflags("AM_CPPFLAGS = -isystem`root-config --incdir` -I$(srcdir)\n", {}) == ([], [])


def test_fopenmp_kept():
    assert cppflags("AM_CPPFLAGS = -fopenmp\n", {}) == (["-fopenmp"], [])


def test_unknown_flag_and_unset_var_reported():
    flags, unknown = cppflags("AM_CPPFLAGS = -I/abs/path -isystem$(NOSUCH)/include -O2\n", {})
    assert flags == [] and unknown == ["-I/abs/path", "-isystem$(NOSUCH)/include", "-O2"]


def test_continuations_and_if_blocks():
    text = "AM_CPPFLAGS = \\\n  -DA \\\n  -DB\n\nif FOO\nAM_CPPFLAGS += -DC\nendif\n"
    assert cppflags(text, {}) == (["-DA", "-DB", "-DC"], [])


def test_cxxflags_read_like_cppflags():
    text = "AM_CXXFLAGS = -I$(OFFLINE_MAIN)/include\nAM_CPPFLAGS = -DX\n"
    assert cppflags(text, {"OFFLINE_MAIN": "/o"}) == (["-I/o/include", "-DX"], [])


def test_geant4_config_gives_geant4_includes():
    # g4simulation packages, jetbase: the only way Geant4's headers reach their compile (its -D defines are unused)
    text = "AM_CXXFLAGS = `geant4-config --cflags`\n"
    assert cppflags(text, {"G4_MAIN": "/g"}) == (["-isystem/g/include", "-isystem/g/include/Geant4"], [])
    assert cppflags(text, {}) == ([], ["`geant4-config --cflags`"])
    sed = "AM_CXXFLAGS = `geant4-config --cflags | sed 's/-I/-isystem/g'`\n"  # g4main, g4mvtx
    assert cppflags(sed, {"G4_MAIN": "/g"}) == (["-isystem/g/include", "-isystem/g/include/Geant4"], [])


def test_per_target_flags_reported():
    assert cppflags("libx_la_CXXFLAGS = -w\nliby_la_CPPFLAGS = -DY\n", {}) == ([], ["-w", "-DY"])
    assert cppflags("x_CPPFLAGS = $(AM_CPPFLAGS)\n", {}) == ([], [])  # metadata: the package's own flags again


def test_duplicates_removed():
    assert cppflags("AM_CPPFLAGS = -DA -DA\nAM_CPPFLAGS += -DA\n", {}) == (["-DA"], [])


def test_built_matches_whole_names():
    text = "libx_la_SOURCES = \\\n  MyFoo.cc \\\n  Bar.cc\n"
    assert is_built("Bar.cc", text) and is_built("MyFoo.cc", text)
    assert not is_built("Foo.cc", text)


def test_built_when_the_makefile_finds_its_sources():
    assert is_built("New.cc", "S = $(notdir $(wildcard $(srcdir)/*.cc))\n")
    assert is_built("New.cc", "S = $(wildcard *.cc)\n") and is_built("New.cc", "S = ${wildcard ${srcdir}/*.cc}\n")
    assert not is_built("New.cc", "# S = $(wildcard $(srcdir)/*.cc)\nS = Old.cc\n")  # a comment
    assert not is_built("New.cc", "H = $(wildcard $(srcdir)/*.h)\n")  # headers only
    assert not is_built("New.cc", "S = $(wildcard $(srcdir)/sub/*.cc) $(wildcard Old*.cc)\n")  # other files
    assert finds("H = $(wildcard $(srcdir)/*.h)\n", ".h") and not finds("H = $(wildcard $(srcdir)/*.hpp)\n", ".h")


def test_filter_out_drops_matching_files_of_a_wildcard():
    real = "S = $(filter-out testexternals.cc %_Dict.cc,$(notdir $(wildcard $(srcdir)/*.cc)))\n"  # KFParticle_sPHENIX
    assert is_built("A.cc", real) and not is_built("Broken_Dict.cc", real) and not is_built("testexternals.cc", real)
    exact = "S = $(filter-out Old.cc,$(wildcard *.cc))\n"
    assert not is_built("Old.cc", exact) and is_built("New.cc", exact) and is_built("Old2.cc", exact)
    braces = "S = ${filter-out $(srcdir)/%_Dict.cc ${srcdir}/Old.cc,$(wildcard $(srcdir)/*.cc)}\n"
    assert not is_built("X_Dict.cc", braces) and not is_built("Old.cc", braces) and is_built("A.cc", braces)
    assert is_built("X_Dict.cc", "S = $(wildcard *.cc)\n")  # no filter-out: all built
    assert is_built("Old.cc", "S = $(filter-out Old.cc,$(wildcard *.cc))\nT = Old.cc\n")  # named elsewhere


def test_filter_out_applies_only_to_the_wildcard_it_encloses():
    both = "libx_la_SOURCES = $(wildcard *.cc) $(filter-out Old.cc,$(wildcard *.cc))\n"
    assert is_built("Old.cc", both)  # the first wildcard is not filtered
    closed = "libx_la_SOURCES = $(filter-out Old.cc,$(EXTRA)) $(wildcard *.cc)\n"
    assert is_built("Old.cc", closed)  # that filter-out ends before the wildcard
    nested = "S = $(filter-out A.cc,$(notdir ${filter-out B.cc,$(wildcard *.cc)}))\n"
    assert not is_built("A.cc", nested) and not is_built("B.cc", nested) and is_built("C.cc", nested)
    inner = "S = $(filter-out A.cc,$(wildcard *.cc) $(filter-out B.cc,$(wildcard *.cc)))\n"
    assert not is_built("A.cc", inner) and is_built("B.cc", inner)


def test_clean_joins_continuations_before_dropping_comments():
    from csdebug.makefile_am import clean

    text = "# disabled \\\nlibx_la_SOURCES = $(wildcard *.cc)\nA = 1 # note\nB = a\\#b\n"
    assert clean(text) == "\nA = 1 \nB = a\\#b\n"
    assert not is_built("New.cc", clean(text))


def test_built_after_slash_or_paren():
    assert is_built("A.cc", "x_SOURCES = sub/A.cc\n") and is_built("B.cc", "y = $(wildcard B.cc)\n")


@pytest.mark.skipif(not CORESOFTWARE.is_dir(), reason="no coresoftware checkout beside dev-tools")
def test_real_makefiles():
    kfp = (CORESOFTWARE / "offline/packages/KFParticle_sPHENIX/Makefile.am").read_text(encoding="utf-8")
    assert "-DHomogeneousField" in cppflags(kfp, STACK)[0]

    trackreco = CORESOFTWARE / "offline/packages/trackreco"
    text = (trackreco / "Makefile.am").read_text(encoding="utf-8")
    dead = {"AssocInfoContainer.cc", "AssocInfoContainerv1.cc", "PHActsGSF.cc", "PHTrackSetCopyMerging.cc"}
    assert {p.name for p in trackreco.glob("*.cc") if not is_built(p.name, text)} == dead

    unknown = {}
    for makefile in CORESOFTWARE.rglob("Makefile.am"):
        bad = cppflags(makefile.read_text(encoding="utf-8", errors="replace"), STACK)[1]
        if bad:
            unknown[makefile.relative_to(CORESOFTWARE).as_posix()] = bad
    assert unknown == {"generators/PHJewel/Makefile.am": ["-w"]}
