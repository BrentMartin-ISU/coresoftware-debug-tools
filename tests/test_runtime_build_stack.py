"""csdebug/runtime/build.py for real: the canary built with the stack's g++ and the ubsan pass's flags reports from
canary.cc as soon as it is loaded, with a stack trace that names functions (the design's "readable stacks" check)."""

import re
import subprocess
from pathlib import Path

import pytest

from csdebug import settings, stack
from csdebug.runtime import build, setup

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
    assert re.search(r"#\d+ 0x[0-9a-f]+ in \S*csdebug_canary\S* .*canary\.cc:\d+", logs), logs  # a named frame
