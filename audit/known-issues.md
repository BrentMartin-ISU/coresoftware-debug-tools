# Known issues in the sweep tools

Open problems in `csdebug/sweep.py`, `csdebug/audit.py` and `csdebug/writeup.py`, found in the final reviews and not fixed yet.
Each line: what goes wrong, when, and what to do about it. Remove a line when its fix lands.

## Can change the numbers

- **Hits in headers outside the package are counted in it.** Analyzer warnings whose path ends in another
  package's header or a release header (trackreco shows `offline/framework/phool/PHPointerList.h` and three Acts
  headers under the release) are kept despite the header filter, so the same header hit is counted again in every
  package that includes it: the include fan-out the design rules out. Cause (checked 2026-12-13): clang-tidy keeps a
  header warning when the analyzer's path starts in the package's `.cc` (trackreco's `DSTClusterPruning.cc:61` ends in
  `phool/PHPointerList.h:90`; the same hit appears in trackreco, tpccalib, g4eval and g4tpc, never in phool's own
  sweep, so dropping it would lose it). **Chosen fix (plan A, Brent 2026-12-13, to plan after the audit):** keep
  outside hits in the package baselines (new/fixed per package still work), but count, show and judge each once,
  under the package owning the file, with "reached from: <packages>"; its verdict lives in the owner's audit file.
  Hits in release headers (Acts under the release) go to an "outside coresoftware" section with `audit/_release.toml`.
  Rejected: dropping outside hits (loses bugs only callers can trigger); counting in one includer (arbitrary).
- **Package prefixes overlap in the header filter.** A package's header filter is its folder as a prefix, so
  `offline/packages/tpc` also takes headers from `offline/packages/tpccalib/`, and `trackbase` from
  `trackbase_historic/`. A header hit there can be counted in two packages. Check the full sweep's results for a hit
  that appears under two packages before the write-up is shared. Fix: end the filter at the folder (`<package>/`).

- **A clang-tidy crash can hide behind a compile error.** When some file already failed to compile, a crash of the
  tool on another file is not told apart (`tidy.tool_failed`). The package is not done anyway (the error blocks it),
  but the crash goes unnamed. Unverified whether the header filter can also hide a compile error in a header outside
  the package: needs a WSL check.
- **"N files failed to compile" counts error locations, not files.** An error in a header counts as one "file" no
  matter how many `.cc` files include it (trackreco's 1 failure is a trackbase header). The done-check uses the built
  files' errors, so it is right; only the count reads oddly.
- **The analyzer misses the two commonest null bugs** (listed as blind spots in `csdebug/cases/expected.toml`): a null
  returned by a helper (`findNode::getClass`), and a null check that prints with `std::cout`. `clang --analyze` finds
  the second with `c++-stdlib-inlining=false`; passing that through clang-tidy did not work yet.

## Shown wrongly or not at all

- **Markdown breaks on some text.** A `|` in a blind-spot reason splits its table cell; `<int>` in a message
  disappears on GitHub; backticks in a message break its formatting. Fix: escape them, or put messages in code.
- **A grown draft hides its count.** A `Claude (draft)` verdict whose hit gained copies shows only as a draft, without
  "count N → M"; the re-check shows once the draft is confirmed.
- **Audits of packages without a run are not shown.** Their files are checked (a typo still stops the write-up), but a
  package that never ran in this checkout, or was renamed or removed, has its verdicts appear nowhere.
- **The draft label repeats itself:** "draft by Claude (draft): ... (Claude (draft), date)".

- **`--list-packages` shows KFP as "never run" before its first package-layout sweep,** while the old
  `sweep-baseline.json` still exists; the first KFP sweep moves it.
- **A single `[hit]` table instead of `[[hit]]`** is refused as "entry 1: not a table": right, but the message does
  not say to use `[[hit]]`.

## Robustness

- **The cases result is checked for its fields, not their types.** A hand-broken `result.json` (`"failed": null` with
  `"ok": false`) gives a traceback in `--list-packages` and the write-up instead of a message. The file is written by
  `cases.py`, so this needs a hand edit to happen.
- **Paths under the Windows home are not shortened.** Only the WSL home becomes `~`; a note path under
  `/mnt/c/Users/<name>/` would show the name. None appear in the real output, and the private-names commit hook (R5)
  checks for it.
- **The KFP baseline move can stop half done.** If both old and new files exist, the stop message names the two
  baselines even when only the last-run file conflicts; and if the second of the two moves fails, the first stays
  moved.
- **`is_built` counts a name in a `#` comment of `Makefile.am` as built.** No real case today.
- **`--stub` appends in place, not atomically.** An interrupted write can leave a half entry; the next load then names
  the bad entry.
- **The slow sweep test writes its baseline inside its temporary clone.** Harmless (the clone is thrown away).

## Building and testing on the cluster

- **The venv's Python needs the stack sourced.** `install.py` makes `.venv` from the stack's Python 3.13 with
  `--copies`, but `libpython3.13.so.1.0` stays in the stack, so `.venv/bin/python` (and `pytest`, `csdebug`) fail with
  "cannot open shared object file" in a fresh shell. Do: source `sphenix_setup.sh -n <release>` first. Fix: say so in
  the README's Tests section and in `install.py`'s closing lines, or set the library path in the venv's activate.
- **The stack's `PYTHONPATH` breaks pytest in the venv.** Once the stack is sourced, its `site-packages` comes before
  the venv's, and `python -m pytest` dies at start loading the `pytest11` entry point `platformdirs.pytest_plugin`
  (`ModuleNotFoundError`), so no test runs. Do: `unset PYTHONPATH` after sourcing the stack (the fast suite then
  passes, 227 tests, checked 2026-12-14). Fix: have `install.py` and the README do it, or run the tests with `python -I`
  / `-E`. Not checked yet: whether `csdebug runtime` and the `stack` tests need the stack's `PYTHONPATH` for ROOT.

- **Fixed 2026-12-14: the stack's `config.site` overwrote the pass's flags.** `CONFIG_SITE` (in the stack's `etc/`)
  sets `CXXFLAGS="-g -O2 -std=c++20"` and `LDFLAGS='-Wl,--enable-new-dtags'` outright, and configure reads it after the
  environment, so every package was built without `-fsanitize=undefined` (0 `__ubsan` symbols); only the canary, built
  apart, had the checks, so "canary reported" and "library: ours" held for a run that checked nothing. Fix: the pass
  writes `<pass folder>/config.site` (the stack's, then its own flags) and points `CONFIG_SITE` at it, and each
  installed library must call `__ubsan_handle_*` or the build stops. Runs before this fix need redoing. Watch: the
  packages build with `-Werror`, and `-O1` with UBSan may warn where `-O2` didn't.

## Runtime analyzer: the recoverable assertions (`csdebug_assert.h`, 2026-12-14)

UBSan can't see a `std::array` or `std::vector` read one past the end through `operator[]` (its `bounds` check
allows index `size()` when only a reference is taken; checked with the stack's GCC 14.2 on a small program; a `jets`
chain run can't confirm it until the packages really carry the checks, see the `config.site` entry above). Plain `-D_GLIBCXX_ASSERTIONS`
sees it but aborts at the first failure. The ubsan pass now carries the assertions in a form that reports and goes
on (see the design, "Next" item 1). Open:

- **A report's own location is the libstdc++ header,** not the package: `.../c++/14.2.0/array:208:1: runtime error:
  libstdc++ assertion ...`. The line in the package is the first frame inside it. A report parser that groups by the
  report line puts every assertion in "outside"; it has to take the first frame in a checked package instead.
  Done 2026-12-14: `csdebug/runtime/report.py` does (Task 1).
- **Frames in package libraries are not named in the log.** UBSan's symbolizer has started before they load, so their
  frames read `<null> (libjetbackground.so+0x1199)`. `addr2line -f -C -i -e <library> <offset - 1>` names them,
  inlined callers included (checked: it gives the package line under `std::array::operator[]`). Fix: symbolise those
  frames when the logs are read.
- **One report per call site, not per event.** A bug that fires every event is one line; the count of firings is not
  kept. Add a counter per site, written at exit, if the counts matter.
- **Only code compiled in the checked packages is checked.** A container read inside a release library (an unchecked
  package) is not seen, as with UBSan.
- **The call site's outer inlined frames are lost.** `__sanitizer_symbolize_pc` names only the innermost inlined
  function: the `jets` report's frame #0 is `std::array::operator[]` (array:208) and #1 jumps to
  `BeamBackgroundFilterAndQA::ApplyFilters`, without `StreakSidebandFilter::ApplyFilter` (inlined there) or its line.
  Fix: write module+offset for each frame and expand them with `addr2line -i` when the logs are read.
- **UBSan's vptr check reports `findNode::getClass` in every package** (`phool/getClass.h:41` downcast and `:44`
  member call: the node is a `PHIODataNode<PHObject>` cast to `PHIODataNode<T>`). The framework's own pattern, from a
  release header, so it repeats in each checked package and buries the rest. Decide: a UBSan suppression for
  `getClass.h` (`suppressions=` in `UBSAN_OPTIONS`) or `-fno-sanitize=vptr`, or report it once as a framework finding.
  Done 2026-12-14, the report side: `report.quiet` counts them under the rule `phool getClass cast` (only those two
  messages, at `getClass.h`, for a `PHDataNode`/`PHIODataNode` type) and keeps them out of the rows. The checks still
  run: a suppression or `-fno-sanitize=vptr` would also hide a real wrong cast elsewhere.
