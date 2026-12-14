"""Writes compile_commands.json for coresoftware files with the CI clang-tidy job's flags.

A compile_commands.json lists, for each source file, the exact compiler command that builds it. clang-tidy and
run-clang-tidy read it (-p <folder>) instead of taking flags after "--". We don't build coresoftware, so we write it.

    python3 -m csdebug.compile_commands [FILE.cc ...]   from the checkout root; default: every .cc of KFParticle_sPHENIX

It goes to out_dir: ~/.cache/csdebug/<checkout folder name>-<hash of its path>/ (one per checkout), with fwd/: forwarding headers for includes
whose installed path differs from the repo path, so they resolve to the checkout (the change under test), not to the
release.
"""

import hashlib
import json
import shutil
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from csdebug import settings, stack

KFP = "offline/packages/KFParticle_sPHENIX"
# installed include path -> the file in the checkout
FWD = {
    "calotrigger/TriggerAnalyzer.h": "offline/packages/trigger/TriggerAnalyzer.h",
    "calotrigger/TriggerRunInfo.h": "offline/packages/trigger/TriggerRunInfo.h",
    "dedxfitter/bethe_bloch.h": "calibrations/tpc/dEdx/bethe_bloch.h",
}
# the release's header folders, as -isystem (with STACK = "none" the variables are unset and they are left out)
RELEASE_INCLUDES = [
    ("OFFLINE_MAIN", "include"),
    ("ROOTSYS", "include"),
    ("OPT_SPHENIX", "include"),
    ("OPT_SPHENIX", "include/eigen3"),
]
# -Wall -Werror -Wshadow -Wno-dangling -std=c++20: the CI clang-tidy job. The repo's .clang-tidy disables
# clang-diagnostic-*, so compiler warnings show only because -Werror makes them errors, as in CI.
CI_FLAGS = ["-Wall", "-Werror", "-Wshadow", "-Wno-dangling", "-std=c++20"]
REPO_INCLUDES = [KFP, "offline/framework", "offline/packages", "simulation/g4simulation", "generators"]


def write_fwd(repo: Path, fwd: Path) -> None:
    for installed, in_repo in FWD.items():
        (fwd / installed).parent.mkdir(parents=True, exist_ok=True)
        (fwd / installed).write_text(f'#include "{repo.as_posix()}/{in_repo}"\n', newline="\n")


def compile_args(repo: Path, file: str, env: Mapping[str, str], fwd: Path, extra: Sequence[str] = ()) -> list[str]:
    """The command for one repo-relative file; -I paths are relative to the entry's directory (the checkout)."""
    gxx = shutil.which("g++", path=env["PATH"])
    if gxx is None:
        raise RuntimeError("no g++ on the stack's PATH")
    clangxx = shutil.which("clang++", path=env["PATH"])
    if clangxx is None:
        raise RuntimeError("no clang++ on the stack's PATH")
    gcc_root = Path(gxx).parent.parent
    directory = file.rsplit("/", 1)[0] if "/" in file else "."
    return [
        clangxx,  # the full path: tools that run the compiler (SonarQube) can't find a bare name outside the stack
        "-c",
        file,
        *CI_FLAGS,
        f"--gcc-toolchain={gcc_root}",
        "-DHomogeneousField",  # AM_CPPFLAGS of the KFParticle_sPHENIX Makefile.am
        f"-I{directory}",
        *(f"-I{d}" for d in REPO_INCLUDES),
        f"-I{fwd}",
        *extra,  # a package's own flags (makefile_am.cppflags), for the sweep: after the checkout, like $(includedir)
        *(a for name, sub in RELEASE_INCLUDES if env.get(name) for a in ("-isystem", f"{env[name]}/{sub}")),
    ]


def out_dir(repo: Path) -> Path:
    """One folder per checkout: two checkouts with the same folder name must not share baselines or runs."""
    path = str(repo.resolve())
    return settings.cache_dir() / f"{repo.name}-{hashlib.sha256(path.encode()).hexdigest()[:8]}"


def write(
    repo: Path, files: list[str], env: Mapping[str, str], extra: Sequence[str] = (), folder: Path | None = None
) -> Path:
    folder = folder or out_dir(repo)
    fwd = folder / "fwd"
    shutil.rmtree(fwd, ignore_errors=True)
    write_fwd(repo, fwd)
    entries = [{"directory": str(repo), "file": f, "arguments": compile_args(repo, f, env, fwd, extra)} for f in files]
    (folder / "compile_commands.json").write_text(json.dumps(entries, indent=1) + "\n", newline="\n")
    return folder


def package_sources(repo: Path, package: str) -> list[str]:
    """Every .cc directly in the package folder, repo-relative."""
    return sorted(p.relative_to(repo).as_posix() for p in (repo / package).glob("*.cc"))


def kfp_sources(repo: Path) -> list[str]:
    return package_sources(repo, KFP)


def main(argv: list[str]) -> int:
    repo = Path.cwd()
    if not (repo / ".clang-tidy").is_file():
        print(
            f"compile_commands: {repo} is not a coresoftware checkout (run it from the checkout root)", file=sys.stderr
        )
        return 2
    try:
        print(write(repo, argv or kfp_sources(repo), stack.stack_env(stack.release())))
    except RuntimeError as e:
        print(f"compile_commands: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
