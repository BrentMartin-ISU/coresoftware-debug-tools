"""csdebug/runtime/layout.py: what a package installs (headers, libraries), from its Makefile.am and configure.ac, and
the headers whose checkout copy differs from the release's (a mixed build)."""

from pathlib import Path

from csdebug.runtime import layout


def _package(checkout: Path, package: str, makefile: str, files: dict[str, str], configure: str = "") -> None:
    folder = checkout / package
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Makefile.am").write_text(makefile)
    if configure:
        (folder / "configure.ac").write_text(configure)
    for name, text in files.items():
        (folder / name).write_text(text)


def test_installed_headers_pkgincludedir(tmp_path):
    _package(
        tmp_path,
        "offline/packages/trackbase",
        "pkgincludedir = $(includedir)/trackbase\npkginclude_HEADERS = \\\n  TrkrDefs.h \\\n  TrkrHit.h\n",
        {},
    )
    found = layout.installed_headers(tmp_path, "offline/packages/trackbase")
    assert set(found) == {"trackbase/TrkrDefs.h", "trackbase/TrkrHit.h"}
    assert found["trackbase/TrkrDefs.h"] == tmp_path / "offline/packages/trackbase/TrkrDefs.h"


FOUND = """\
HEADERS_FOUND = $(notdir $(wildcard $(srcdir)/*.h))
SOURCES_FOUND = $(filter-out testexternals.cc %_Dict.cc,$(notdir $(wildcard $(srcdir)/*.cc)))
pkginclude_HEADERS = $(filter-out %LinkDef.h,$(HEADERS_FOUND))
"""  # a Makefile.am that finds its files instead of listing them


def test_installed_headers_found_by_wildcard(tmp_path):
    files = {"A.h": "", "B.h": "", "ALinkDef.h": "", "A.cc": ""}
    _package(tmp_path, "offline/packages/X", FOUND, files, "AC_INIT(xdir,[1.00])\n")
    found = layout.installed_headers(tmp_path, "offline/packages/X")
    assert found == {f"xdir/{name}": tmp_path / "offline/packages/X" / name for name in ("A.h", "B.h")}


def test_installed_headers_listed_beside_a_wildcard(tmp_path):
    text = "pkginclude_HEADERS = A.h\nALL = $(wildcard $(srcdir)/*.h)\n"  # the list decides, B.h is private
    _package(tmp_path, "offline/packages/X", text, {"A.h": "", "B.h": ""}, "AC_INIT(xdir,[1.00])\n")
    assert set(layout.installed_headers(tmp_path, "offline/packages/X")) == {"xdir/A.h"}


def test_installed_headers_dir_from_configure(tmp_path):
    _package(
        tmp_path,
        "offline/packages/X",
        "pkginclude_HEADERS = A.h\ninclude_HEADERS = Top.h\n",
        {},
        "AC_INIT(xdir,[1.00])\n",
    )
    assert set(layout.installed_headers(tmp_path, "offline/packages/X")) == {"xdir/A.h", "Top.h"}


def test_libraries(tmp_path):
    _package(
        tmp_path, "offline/packages/trackreco", "lib_LTLIBRARIES = \\\n  libtrackreco.la \\\n  libtrackreco_io.la\n", {}
    )
    assert layout.libraries(tmp_path, "offline/packages/trackreco") == ["libtrackreco", "libtrackreco_io"]


def test_libraries_once_each(tmp_path):
    _package(
        tmp_path, "offline/packages/tpc", "lib_LTLIBRARIES = libtpc.la\nlib_LTLIBRARIES += libtpc_io.la libtpc.la\n", {}
    )
    assert layout.libraries(tmp_path, "offline/packages/tpc") == ["libtpc", "libtpc_io"]


def test_header_owners(tmp_path):
    _package(
        tmp_path,
        "offline/packages/trackbase",
        "pkgincludedir = $(includedir)/trackbase\npkginclude_HEADERS = A.h\n",
        {},
    )
    owners = layout.header_owners(tmp_path, ["offline/packages/trackbase"])
    assert owners == {"trackbase/A.h": "offline/packages/trackbase"}


def test_differing_headers_follows_includes(tmp_path):
    checkout, release = tmp_path / "co", tmp_path / "release" / "include"
    _package(
        checkout,
        "offline/packages/trackbase",
        "pkgincludedir = $(includedir)/trackbase\npkginclude_HEADERS = A.h B.h C.h\n",
        {"A.h": "#include <trackbase/B.h>\nint a;\n", "B.h": "int b_new;\n", "C.h": "int c;\n"},
    )
    _package(
        checkout,
        "offline/packages/trackreco",
        "pkgincludedir = $(includedir)/trackreco\npkginclude_HEADERS = R.h\n",
        {"R.cc": '#include "R.h"\n#include <trackbase/A.h>\n', "R.h": "int r_changed;\n"},
    )
    (release / "trackbase").mkdir(parents=True)
    (release / "trackbase" / "A.h").write_text("#include <trackbase/B.h>\nint a;\n")  # same as the checkout
    (release / "trackbase" / "B.h").write_text("int b_old;\n")  # differs
    (release / "trackbase" / "C.h").write_text("int other;\n")  # differs but never included: not reported
    packages = ["offline/packages/trackbase", "offline/packages/trackreco"]
    found = layout.differing_headers(checkout, ["offline/packages/trackreco"], packages, release)
    assert found == ["trackbase/B.h"]  # the checked package's own R.h is never compared


def test_header_missing_from_release_differs(tmp_path):
    checkout, release = tmp_path / "co", tmp_path / "release" / "include"
    _package(
        checkout,
        "offline/packages/base",
        "pkgincludedir = $(includedir)/base\npkginclude_HEADERS = New.h\n",
        {"New.h": ""},
    )
    _package(checkout, "offline/packages/user", "", {"U.cc": "#include <base/New.h>\n"})
    release.mkdir(parents=True)
    packages = ["offline/packages/base", "offline/packages/user"]
    assert layout.differing_headers(checkout, ["offline/packages/user"], packages, release) == ["base/New.h"]


def test_differing_bare_and_sibling_includes(tmp_path):
    checkout, release = tmp_path / "co", tmp_path / "release" / "include"
    _package(
        checkout,
        "offline/packages/base",
        "pkgincludedir = $(includedir)/base\npkginclude_HEADERS = A.h B.h\ninclude_HEADERS = Top.h\n",
        {"A.h": '#include "B.h"\n', "B.h": "int b_new;\n", "Top.h": "int top_new;\n"},
    )
    _package(checkout, "offline/packages/user", "", {"U.cc": '#include "U.h"\n#include <Top.h>\n#include <base/A.h>\n'})
    (release / "base").mkdir(parents=True)
    (release / "base" / "A.h").write_text('#include "B.h"\n')
    (release / "base" / "B.h").write_text("int b_old;\n")
    (release / "Top.h").write_text("int top_old;\n")
    packages = ["offline/packages/base", "offline/packages/user"]
    found = layout.differing_headers(checkout, ["offline/packages/user"], packages, release)
    assert found == ["Top.h", "base/B.h"]  # bare <Top.h>; "B.h" next to base/A.h


def test_quoted_include_falls_back_to_include_root(tmp_path):
    # "Top.h" inside base/A.h with no base/Top.h: the compiler finds include/Top.h, so it is compared
    checkout, release = tmp_path / "co", tmp_path / "release" / "include"
    _package(
        checkout,
        "offline/packages/base",
        "pkgincludedir = $(includedir)/base\npkginclude_HEADERS = A.h\ninclude_HEADERS = Top.h\n",
        {"A.h": '#include "Top.h"\n', "Top.h": "int top_new;\n"},
    )
    _package(checkout, "offline/packages/user", "", {"U.cc": "#include <base/A.h>\n"})
    (release / "base").mkdir(parents=True)
    (release / "base" / "A.h").write_text('#include "Top.h"\n')
    (release / "Top.h").write_text("int top_old;\n")
    packages = ["offline/packages/base", "offline/packages/user"]
    assert layout.differing_headers(checkout, ["offline/packages/user"], packages, release) == ["Top.h"]


def test_libraries_ignore_makefile_comments(tmp_path):
    # make drops everything from an unescaped # to the end of the (joined) line
    makefile = "lib_LTLIBRARIES = libdemo.la # shared library\nlib_LTLIBRARIES += \\\n  libdemo_io.la  # \\\n  not.la\n"
    _package(tmp_path, "offline/packages/demo", makefile, {})
    assert layout.libraries(tmp_path, "offline/packages/demo") == ["libdemo", "libdemo_io"]


def test_differing_headers_under_a_hidden_ancestor(tmp_path):
    # the checkout itself may sit under a hidden folder; only hidden folders inside the package are skipped
    checkout, release = tmp_path / ".work" / "co", tmp_path / "release" / "include"
    _package(
        checkout,
        "offline/packages/base",
        "pkgincludedir = $(includedir)/base\npkginclude_HEADERS = N.h O.h\n",
        {"N.h": "", "O.h": ""},
    )
    _package(checkout, "offline/packages/user", "", {"U.cc": "#include <base/N.h>\n"})
    hidden = checkout / "offline/packages/user/.old"
    hidden.mkdir()
    (hidden / "V.cc").write_text("#include <base/O.h>\n")
    release.mkdir(parents=True)
    packages = ["offline/packages/base", "offline/packages/user"]
    assert layout.differing_headers(checkout, ["offline/packages/user"], packages, release) == ["base/N.h"]


def test_module_classes(tmp_path):
    # the macro reports the module's C++ class; the class name maps back to the package that defines it.
    # a module may inherit SubsysReco indirectly, so follow bases through checked headers.
    # forward declarations are not definitions; library-only classes (not reaching SubsysReco) are ignored.
    _package(
        tmp_path,
        "offline/packages/trackbase",
        "",
        {
            "TrkrDefs.h": "class TrkrDefs {\n};\n",
            "ActsFwd.h": "class ActsGeometry;\nclass PHCASeeding;\n",
        },
    )
    _package(
        tmp_path,
        "offline/packages/trackreco",
        "",
        {
            "PHTrackSeeding.h": "class PHTrackSeeding : public SubsysReco {\n};\n",
            "PHInitVertexing.h": "class PHInitVertexing : public SubsysReco {\n};\n",
            "PHCASeeding.h": "class PHCASeeding : public PHTrackSeeding {\n};\n",
            "PHTruthVertexing.h": "class PHTruthVertexing final : public PHInitVertexing {\n};\n",
            "PHSimpleVertexFinder.h": "class PHSimpleVertexFinder : public SubsysReco {\n};\n",
            "Helper.h": "class Helper {\n};\n",
        },
    )
    _package(
        tmp_path,
        "offline/packages/KFParticle_sPHENIX",
        "",
        {"KFParticle_sPHENIX.h": "template<int N>\nclass KFParticle_sPHENIX : public SubsysReco {\n};\n"},
    )
    found = layout.module_classes(
        tmp_path,
        ["offline/packages/trackbase", "offline/packages/trackreco", "offline/packages/KFParticle_sPHENIX"],
    )
    assert found["PHSimpleVertexFinder"] == "offline/packages/trackreco"
    assert found["PHCASeeding"] == "offline/packages/trackreco"
    assert found["PHTruthVertexing"] == "offline/packages/trackreco"
    assert found["PHTrackSeeding"] == "offline/packages/trackreco"
    # forward declarations must not steal ownership / count as definitions
    assert "ActsGeometry" not in found
    # library-only / non-SubsysReco classes must not make a package look module-owned
    assert "TrkrDefs" not in found
    assert "Helper" not in found
    assert "KFParticle_sPHENIX" not in found


def test_reached_headers(tmp_path):
    _package(
        tmp_path,
        "offline/packages/base",
        "pkgincludedir = $(includedir)/base\npkginclude_HEADERS = A.h B.h C.h Gone.h\n",
        {"A.h": '#include "B.h"\n', "B.h": "", "C.h": ""},
    )
    _package(tmp_path, "offline/packages/user", "", {"U.cc": "#include <base/A.h>\n#include <base/Gone.h>\n"})
    owned = layout.installed_headers(tmp_path, "offline/packages/base")
    found = layout.reached_headers(tmp_path, "offline/packages/user", owned)
    assert found == {name: owned[name] for name in ("base/A.h", "base/B.h")}
