"""csdebug/runtime/build.py for real: the canary built with the stack's g++ and the ubsan pass's flags reports from
canary.cc as soon as it is loaded, with a stack trace that names functions (the design's "readable stacks" check)."""

import re
import subprocess
from pathlib import Path

import pytest

from csdebug import settings, stack
from csdebug.runtime import build, report, setup

pytestmark = [
    pytest.mark.stack,
    pytest.mark.skipif(
        not Path(settings.setup_script(settings.load_config()) or "").is_file(),
        reason="CVMFS stack not mounted (or STACK = none)",
    ),
    pytest.mark.skipif(
        setup.host_problem(settings.load_config(), setup.read_os_release()) is not None,
        reason="not an EL host matching the stack: its g++ can't link here (cluster nodes only)",
    ),
]

LOADER = r"""
#include <dlfcn.h>
#include <stdio.h>
int main(int argc, char **argv)
{
  if (!dlopen(argv[1], RTLD_NOW)) { fprintf(stderr, "%s\n", dlerror()); return 3; }
  return 0;
}
"""


STREAK = r"""
#include <array>
#include <cstdio>
struct Tower { float energy; };
// StreakSidebandFilter.cc:83: the neighbour below phi bin 0 is index size(), one past the row
__attribute__((noinline)) float down(const std::array<std::array<Tower, 64>, 24>& towers, std::size_t iPhi)
{
  const std::size_t iDown = (iPhi == 0) ? towers.front().size() : iPhi - 1;
  return towers[3][iDown].energy;
}
int main()
{
  static std::array<std::array<Tower, 64>, 24> towers{};
  float sum = 0;
  for (int event = 0; event < 3; ++event) sum += down(towers, 0);
  std::printf("reached the end %g\n", sum);
  return 0;
}
"""


def test_assertions_report_and_go_on(tmp_path):
    # UBSan alone is silent on this read (bounds allows one past the end through a reference); the recoverable
    # assertions report it once per call site and the program runs to its end
    env = build.build_env(stack.stack_env(stack.release()), tmp_path / "install")
    build.build_assert_handler(tmp_path, env)
    (tmp_path / "streak.cc").write_text(STREAK)
    lib = tmp_path / "install" / "lib"
    flags = [*env["CXXFLAGS"].split(), *env["LDFLAGS"].split()]
    compile_ = ["g++", *flags, "-o", "streak", "streak.cc", *env["LIBS"].split(), f"-Wl,-rpath,{lib}"]
    subprocess.run(compile_, cwd=tmp_path, env=env, check=True, timeout=120)
    log = tmp_path / build.ASSERT_LOG
    run_env = {**env, "UBSAN_OPTIONS": "print_stacktrace=1:halt_on_error=0", "CSDEBUG_ASSERT_LOG": str(log)}
    p = subprocess.run([str(tmp_path / "streak")], env=run_env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0 and "reached the end" in p.stdout, p.stderr
    text = log.read_text()
    assert text.count("runtime error: libstdc++ assertion '__n < this->size()'") == 1, text  # 3 calls, 1 site
    assert re.search(r"#0 0x[0-9a-f]+ in ", text), text


# the read sits in a function inlined into its caller, as StreakSidebandFilter::ApplyFilter was in the jets chain
INLINED = r"""
#include <array>
#include <cstdio>
static inline __attribute__((always_inline)) float apply_filter(const std::array<float, 64>& row, std::size_t i)
{
  return row[i];  // the bad read
}
__attribute__((noinline)) float apply_filters(const std::array<float, 64>& row, std::size_t i)
{
  return 1 + apply_filter(row, i);
}
int main(int argc, char**)
{
  volatile int top = 2147483647;
  top = top + argc;  // UBSan names no frame before its own first report; in a chain that is the canary's
  static std::array<float, 64> row{};
  std::printf("reached the end %g\n", apply_filters(row, 63 + argc));
  return 0;
}
"""


def test_assertion_names_the_inlined_function(tmp_path):
    env = build.build_env(stack.stack_env(stack.release()), tmp_path / "install")
    build.build_assert_handler(tmp_path, env)
    source = tmp_path.resolve() / "pkg" / "filter.cc"
    source.parent.mkdir()
    source.write_text(INLINED)
    lib = tmp_path / "install" / "lib"
    flags = [*env["CXXFLAGS"].split(), *env["LDFLAGS"].split()]
    compile_ = ["g++", *flags, "-o", "filter", str(source), *env["LIBS"].split(), f"-Wl,-rpath,{lib}"]
    subprocess.run(compile_, cwd=tmp_path, env=env, check=True, timeout=120)
    log = tmp_path / build.ASSERT_LOG
    run_env = {**env, "UBSAN_OPTIONS": "print_stacktrace=1:halt_on_error=0", "CSDEBUG_ASSERT_LOG": str(log)}
    p = subprocess.run([str(tmp_path / "filter")], env=run_env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0 and "reached the end" in p.stdout, p.stderr
    text = log.read_text()
    (found,) = report.parse_ubsan(text)
    names = [f.message for f in found.frames]
    assert "apply_filter" in names, text  # a static function prints without its arguments
    assert names[names.index("apply_filter") + 1].startswith("apply_filters("), text
    numbers = re.findall(r"^ +#(\d+) ", text, re.M)
    assert numbers == [str(i) for i in range(len(numbers))], text
    line = INLINED.splitlines().index("  return row[i];  // the bad read") + 1
    roots = report.Roots(str(tmp_path.resolve()), ["pkg"], {}, {})
    assert report.place(found, roots)[:2] == ("pkg/filter.cc", line), text


def test_assertion_log_in_a_missing_folder_goes_to_stderr(tmp_path):
    # the log can't be opened: the report is not lost, it goes to stderr, and the program still reaches its end
    env = build.build_env(stack.stack_env(stack.release()), tmp_path / "install")
    build.build_assert_handler(tmp_path, env)
    (tmp_path / "streak.cc").write_text(STREAK)
    lib = tmp_path / "install" / "lib"
    flags = [*env["CXXFLAGS"].split(), *env["LDFLAGS"].split()]
    compile_ = ["g++", *flags, "-o", "streak", "streak.cc", *env["LIBS"].split(), f"-Wl,-rpath,{lib}"]
    subprocess.run(compile_, cwd=tmp_path, env=env, check=True, timeout=120)
    log = tmp_path / "no-such-folder" / build.ASSERT_LOG
    run_env = {**env, "UBSAN_OPTIONS": "print_stacktrace=1:halt_on_error=0", "CSDEBUG_ASSERT_LOG": str(log)}
    p = subprocess.run([str(tmp_path / "streak")], env=run_env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0 and "reached the end" in p.stdout, p.stderr
    assert p.stderr.count("runtime error: libstdc++ assertion '__n < this->size()'") == 1, p.stderr
    assert not log.parent.exists()


def test_canary_reports(tmp_path):
    env = stack.stack_env(stack.release())
    lib = build.build_canary(tmp_path, env)
    (tmp_path / "loader.c").write_text(LOADER)
    subprocess.run(["gcc", "-o", "loader", "loader.c", "-ldl"], cwd=tmp_path, env=env, check=True, timeout=120)
    run_env = {**env, "UBSAN_OPTIONS": f"print_stacktrace=1:halt_on_error=0:log_path={tmp_path}/ubsan"}
    p = subprocess.run([str(tmp_path / "loader"), str(lib)], env=run_env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    logs = "".join(f.read_text() for f in tmp_path.glob("ubsan.*"))
    assert re.search(r"canary\.cc:\d+:\d+: runtime error: signed integer overflow", logs), logs
    assert build.CANARY_FRAME.search(logs), logs  # a named frame


def test_watcher_builds(tmp_path):
    env = stack.stack_env(stack.release())
    lib = build.build_watcher(tmp_path, env)
    p = subprocess.run(["nm", "-D", str(lib)], env=env, capture_output=True, text=True, check=True, timeout=120)
    assert re.search(r" T csdebug_watch$", p.stdout, re.M), p.stdout
