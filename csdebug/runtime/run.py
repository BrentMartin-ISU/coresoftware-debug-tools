"""csdebug runtime: a chain run with its packages rebuilt with UBSan (cluster only).

    csdebug runtime --chain kfp [--package PKG ...] [-- MACRO ARGS ...]     (from the coresoftware checkout)

Order: the setup check (anything missing: one line each, exit 2) -> the chain file -> the mixed-header check -> the
canary and each package built into out/<checkout>/runtime/ubsan/install (this clone) -> the macro run with that install
first on the library and include paths, UBSan logging to out/<checkout>/runtime/runs/<time>/ -> a summary.
MACRO ARGS become the macro's arguments, joined with commas: `-- 100` runs Fun4All_HF.C(100); a string needs its
C++ quotes: `-- 100 '"my.list"'`.

Prints the run folder, grouped runtime findings (by package/module), quieted noise counts, each package's status, and
the MIXED/canary/exit reason. Exit 0: the run finished, the canary reported and every listed library was ours; 1: it
ran but something above failed; 2: it could not run.
"""

import argparse
import contextlib
import fcntl
import json
import os
import platform
import re
import subprocess
import sys
import time
import tomllib
from collections import Counter
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path

from csdebug import settings, stack
from csdebug.clang_tidy import check_checkout
from csdebug.finding import to_json
from csdebug.runtime import build, layout, report, setup
from csdebug.sweep import packages as all_packages

LOG_CAP = 1 << 30  # bytes of UBSan logs read; past it the summary says so
CANARY_REPORT = re.compile(r"canary\.cc:\d+:\d+: runtime error")


def run_env(env: Mapping[str, str], install: Path, run_dir: Path, canary: Path) -> dict[str, str]:
    """The stack's environment with the checked install first, UBSan logging to the run folder, and the canary."""
    out = dict(env)
    for name, value in (("LD_LIBRARY_PATH", f"{install}/lib"), ("ROOT_INCLUDE_PATH", f"{install}/include")):
        out[name] = value + (":" + env[name] if env.get(name) else "")
    out["UBSAN_OPTIONS"] = f"print_stacktrace=1:halt_on_error=0:log_path={run_dir}/ubsan"
    out["CSDEBUG_ASSERT_LOG"] = str(run_dir / build.ASSERT_LOG)
    out["CSDEBUG_CANARY"] = str(canary)
    return out


def loaded_libs(stdout: str) -> list[str] | None:
    """The CSDEBUG_LIB lines the macro's end block printed; None when there are none (it never got there)."""
    libs = [line.split(" ", 1)[1].strip() for line in stdout.splitlines() if line.startswith("CSDEBUG_LIB ")]
    return libs or None


def ran_modules(stdout: str) -> dict[str, str] | None:
    """Module name -> C++ class, from CSDEBUG_RAN lines (only modules with time > 0); None when none were printed."""
    ran: dict[str, str] = {}
    for line in stdout.splitlines():
        if line.startswith("CSDEBUG_RAN "):
            _, module, cls = line.split(None, 2)
            ran[module] = cls
    return ran or None


def where_loaded(name: str, libs: list[str], install: Path) -> str:
    """Where library `name` (libtrack_reco) was loaded from: "ours", "release (<folder>)" or "not loaded"."""
    found = [lib for lib in libs if Path(lib).name.startswith(name + ".so")]
    ours = [lib for lib in found if Path(lib).is_relative_to(install)]
    theirs = [lib for lib in found if not Path(lib).is_relative_to(install)]
    if ours and theirs:
        return f"both (ours and release {Path(theirs[0]).parent}): not proven checked"
    if ours:
        return "ours"
    return f"release ({Path(theirs[0]).parent})" if theirs else "not loaded"


def header_hits(rows: list[report.Row], checked: list[str], roots: report.Roots) -> dict[str, str]:
    """For each unchecked package a row landed in, the checked package whose frame it was reached through."""
    hits: dict[str, str] = {}
    checked_set = set(checked)
    for row in rows:
        owner = row.package
        if owner is None or owner in checked_set:
            continue
        for note in row.finding.evidence[0][1:]:
            via = report.package_of(note.path, roots)
            if via in checked_set:
                hits.setdefault(owner, via)
                break
    return hits


def statuses(
    packages: list[str],
    libs: list[str] | None,
    ran: dict[str, str] | None,
    install: Path,
    libraries: dict[str, list[str]],
    classes: dict[str, str],
    reached: dict[str, str],
) -> dict[str, str]:
    """Per package: checked, checked (ran: unknown), loaded but never ran, headers only, release copy, or unknown."""
    result: dict[str, str] = {}
    ran_classes = set((ran or {}).values())
    for package in packages:
        if package in reached:
            result[package] = f"headers only, via {reached[package]}"
            continue
        names = libraries.get(package, [])
        if libs is None:
            result[package] = "unknown (no CSDEBUG_LIB lines: the macro ended early or lacks its csdebug block)"
            continue
        if not names:
            result[package] = "unknown (no libraries found in its Makefile.am)"
            continue
        places = [where_loaded(name, libs, install) for name in names]
        bad = next((place for place in places if place != "ours"), None)
        if bad is not None:
            result[package] = "not loaded" if bad == "not loaded" else "release copy loaded"
            continue
        if ran is None:
            result[package] = "checked (ran: unknown)"
        elif any(cls for cls, owner in classes.items() if owner == package and cls in ran_classes):
            result[package] = "checked"
        elif not any(owner == package for owner in classes.values()):
            result[package] = "checked"  # library-only: no SubsysReco module to run
        else:
            result[package] = "loaded but never ran"
    return result


def summary(
    rows: list[report.Row],
    package_statuses: dict[str, str],
    mixed: list[str],
    canary_ok: bool,
    returncode: int,
    quieted: Counter[str] | None = None,
    capped: bool = False,
) -> list[str]:
    """The run summary: mixed headers, rows grouped by package, quieted counts, statuses, and the exit reason."""
    lines: list[str] = []
    if mixed:
        more = " ..." if len(mixed) > 10 else ""
        lines.append(f"MIXED: {len(mixed)} headers differ from the release: {', '.join(mixed[:10])}{more}")
    errors = sum(row.count for row in rows)
    asserts = sum(row.count for row in rows if row.finding.check == "assert")
    if rows:
        by_package: dict[str | None, list[report.Row]] = {}
        for row in rows:
            by_package.setdefault(row.package, []).append(row)
        for package, group in by_package.items():
            label = package or "outside checked packages"
            lines.append(f"{label}:")
            for row in group:
                modules = f"  [{', '.join(row.modules)}]" if row.modules else ""
                suspect = "  (suspect: mixed headers)" if row.suspect else ""
                count = f"  x{row.count}" if row.count != 1 else ""
                lines.append(f"  {row.finding.file}:{row.finding.line}: {row.finding.message}{modules}{count}{suspect}")
    lines.append(f"{errors} runtime errors in {len(rows)} findings")
    if asserts:
        lines.append(f"  {asserts} of them libstdc++ assertions (container bounds; one per call site)")
    if quieted:
        lines.append("quieted: " + ", ".join(f"{name}: {n}" for name, n in sorted(quieted.items())))
    lines.append(
        "canary: reported (the checks were active)" if canary_ok else "canary: MISSING: the checks were not active"
    )
    for package, status in package_statuses.items():
        lines.append(f"{package}: {status}")
    if returncode < 0:
        lines.append(f"crash (signal {-returncode}){': possibly a header mismatch' if mixed else ''}")
    elif returncode > 0:
        lines.append(f"the macro ended with exit code {returncode}")
    if capped:
        lines.append(f"logs past {LOG_CAP >> 20} MiB were not read")
    return lines


def _read_logs(run_dir: Path) -> tuple[list[str], bool]:
    texts, total = [], 0
    for path in sorted(run_dir.glob("ubsan.*")):
        if total >= LOG_CAP:
            return texts, True
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read(LOG_CAP - total)
        total += len(text)
        texts.append(text)
    return texts, total >= LOG_CAP


@contextlib.contextmanager
def checkout_lock(folder: Path) -> Iterator[None]:
    """One run at a time per checkout: a second one would reset the install the first is about to run."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "lock", "w", encoding="utf-8") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(f"another csdebug runtime is using {folder}; wait for it to finish") from None
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="csdebug runtime", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--chain", required=True, help="the chain to run: chains/<CHAIN>/chain.toml")
    parser.add_argument("--package", action="append", default=[], help="also rebuild this package (repeatable)")
    parser.add_argument("--jobs", type=int, default=8, help="make -j (default 8)")
    parser.add_argument("--timeout", type=int, default=6 * 3600, help="seconds the macro may run (default 6 h)")
    parser.add_argument("macro_args", nargs="*", help="after --: the macro's arguments")
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0)
    try:
        config = settings.load_config()
    except (OSError, ValueError, tomllib.TOMLDecodeError) as e:
        print(f"runtime: config.local.toml: {e}", file=sys.stderr)
        return 2
    problems = setup.setup_problems(platform.system(), config, os.environ)
    if problems:
        for problem in problems:
            print(f"runtime: {problem}", file=sys.stderr)
        return 2
    with contextlib.ExitStack() as held:
        checkout = Path.cwd()
        try:
            check_checkout(checkout)
            env = stack.stack_env(stack.release())
            chain = setup.load_chain(args.chain, checkout)
            packages = list(chain.packages) + [p for p in args.package if p not in chain.packages]
            for package in args.package:
                if not (checkout / package / "Makefile.am").is_file():
                    raise ValueError(f"{package} has no Makefile.am in {checkout}")
            mixed = layout.differing_headers(
                checkout, packages, all_packages(checkout), Path(env["OFFLINE_MAIN"]) / "include"
            )
            folder = build.pass_dir(checkout)
            held.enter_context(checkout_lock(folder))  # held through the build and the run
            print(f"runtime: building the canary and {len(packages)} packages in {folder}", flush=True)
            build.reset_install(folder)
            canary = build.build_canary(folder, env)
            build.build_assert_handler(folder, env)  # before the packages: they all link it
            for package in packages:
                print(f"runtime: building {package}", flush=True)
                build.build_package(checkout, package, folder, env, args.jobs)
        except (RuntimeError, ValueError, OSError, build.BuildError) as e:
            print(f"runtime: {e}", file=sys.stderr)
            return 2
        run_dir = folder.parent / "runs" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        call = f"{chain.macro}({', '.join(args.macro_args)})"
        started = time.monotonic()
        try:
            run_dir.mkdir(parents=True)
            print(f"runtime: running {call} in {run_dir}", flush=True)
            with open(run_dir / "root.log", "w", encoding="utf-8") as out:
                try:
                    returncode = subprocess.run(
                        ["root.exe", "-b", "-q", call],
                        cwd=run_dir,
                        env=run_env(env, folder / "install", run_dir, canary),
                        stdout=out,
                        stderr=subprocess.STDOUT,
                        timeout=args.timeout,
                    ).returncode
                except subprocess.TimeoutExpired:  # it started: the summary still reads what it wrote
                    print(f"runtime: the macro ran past --timeout {args.timeout} s and was stopped", file=sys.stderr)
                    returncode = -9
            stdout = (run_dir / "root.log").read_text(encoding="utf-8", errors="replace")
            ubsan, capped = _read_logs(run_dir)
        except OSError as e:  # a full disk, no access, no root.exe: it could not run
            print(f"runtime: {e}", file=sys.stderr)
            return 2
        reports: list[report.Report] = []
        for text in ubsan:
            reports.extend(report.parse_ubsan(text))
        kept, quieted = report.quiet(reports)
        roots = report.Roots(str(checkout.resolve()), packages, layout.header_owners(checkout, packages))
        rows = report.group(kept, roots, set(packages) if mixed else set())
        suspect = set(packages) if mixed else set()
        rows = [report.Row(r.finding, r.package, r.count, r.modules, r.package in suspect) for r in rows]
        classes = layout.module_classes(checkout, packages)
        reached = header_hits(rows, packages, roots)
        libraries = {p: layout.libraries(checkout, p) for p in packages}
        package_statuses = statuses(
            packages, loaded_libs(stdout), ran_modules(stdout), folder / "install", libraries, classes, reached
        )
        canary_ok = any(CANARY_REPORT.search(text) for text in ubsan)
        lines = summary(rows, package_statuses, mixed, canary_ok, returncode, quieted=quieted, capped=capped)
        payload = to_json([row.finding for row in rows])
        payload["run"] = {
            "statuses": package_statuses,
            "mixed": mixed,
            "canary": canary_ok,
            "returncode": returncode,
            "seconds": round(time.monotonic() - started, 3),
            "rows": [{"count": row.count, "modules": list(row.modules), "suspect": row.suspect} for row in rows],
        }
        print(f"runtime: {run_dir}")
        for line in lines:
            print(f"  {line}")
        try:
            (run_dir / "findings.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        except OSError as e:
            print(f"runtime: could not write findings.json: {e}", file=sys.stderr)
            return 2
        bad = (not canary_ok) or any(status == "release copy loaded" for status in package_statuses.values())
        return 1 if bad or returncode != 0 else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
