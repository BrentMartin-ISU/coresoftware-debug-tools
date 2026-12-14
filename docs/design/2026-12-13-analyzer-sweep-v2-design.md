# Analyzer sweep v2: path notes, rebuilt bugs, per-package coverage, audit and write-up

Full design. Approach approved 2026-12-13, after a design exam (note: `Claude outputs/docs/learn/2026-12-13-design-analyzer-sweep-v2.md`).
Builds on the KFP sweep (`2026-12-13-clang-analyzer-sweep-design.md`, committed as 875b73cd4).

## Why

The KFP sweep works end to end. Its first hit (`KFParticle_candidateSelection.cc:201`, a null `track` through a
`dynamic_cast`) was triaged as a false alarm in minutes, but only by rerunning clang-tidy by hand for its path notes,
which the sweep throws away. And the exam showed that none of Brent's three real bugs would be flagged by the
analyzer: the EventEvaluator `:539` overflow (no array-bounds check among the 133 enabled), the GlobalVertexMap
`CopyTo` leak (the allocation is in a virtual `CloneMe()` in another file), the PID-on-intermediates rejection (a
logic bug). A clean sweep therefore means little until we know what it can and cannot see.

Goal: an exhaustive, trustworthy static sweep of all of coresoftware, one package at a time, with every hit judged,
and a write-up for Brent first. The tool is likely the most useful part of the harness for the rest of the
collaboration, so its outputs must be shareable (repo-relative paths, no private names, no run data).

## Goals

1. **Path notes:** every new hit prints the analyzer's path, so it can be triaged without rerunning anything.
2. **Rebuilt bugs:** small cases that reproduce real bug classes, each with its expected result, "flagged by <check>"
   or "not flagged". The suite measures what the sweep can see; a "not flagged" case is a known blind spot, written
   down, not a failing test.
3. **Per-package coverage:** `sweep.py --package <dir>` for any coresoftware package, with its own baseline. A
   package's flags are the CI job's generic flags plus the defines from its `Makefile.am`.
4. **Audit and write-up:** one audit file per package holding Brent's verdict on each hit; a write-up generated from
   the baselines and audits.
5. **More analyzers (later, separate plan):** further static checks first (alpha array-bounds, cppcheck), then
   ASan/UBSan where a workload exists (KFP through kfpcheck).

## Success, per package (checkable)

A package is **done** when all of these hold, and the write-up shows each:
- 0 built files failed to compile in its sweep (not-built files are listed, never blocking);
- the rebuilt-bug suite passes (every case gives its expected result) on the same stack;
- every hit in its baseline has a verdict in its audit file;
- its blind spots are listed: the rebuilt-bug classes marked "not flagged".

0 hits is never reported as "clean" alone: the package line always shows the blind-spot list beside it.

## Non-goals

- Fixing hits in coresoftware. Fixes go through the normal PR path, outside this tool, one at a time.
- Running from a hook or in CI.
- Runtime tools outside KFP until a package has a workload (goal 5, later).

## Anti-goals

- Counts that move with include fan-out (one header bug counted once per includer).
- A verdict silently lost: a hit whose key changes must show up as "verdict needs re-check", never vanish.
- A package reported clean when its files did not compile.

## Approaches

**Notes.** (a, picked) Attach notes in `tidy.parse_diagnostics`, but keep them out of the de-duplication: a
warning is the same hit whatever path reached it, and keeps every distinct path seen. (b) A second parser in
`sweep.py` only: leaves `tidy.py` alone but duplicates the parsing. Picked (a) after the exam's trace: putting notes
in the tuple, as first planned, would have made a header hit reached from two `.cc` files count twice.

**Trust check.** (a, picked: Brent) Rebuild the real bug classes as cases with expected results. (b) Textbook bugs
only: passes easily and proves nothing about the bugs that actually happen here.

**Coverage.** (a, picked: Brent) One package at a time, each with its own baseline and its own done-check. (b) One
run over all 1,327 files: one baseline, but a compile failure or a noisy package hides in the total.

**Flags.** (a, picked) Generic CI flags + the package's `-D` defines from `Makefile.am`. (b) Real compile commands
from a build (bear or an automake dry run): exact, but needs a full build we don't do locally. (a) rests on an
unverified claim; see Accepted risks.

**Verdicts.** (a, picked: Brent) A separate audit file per package. (b) Verdicts inside the baseline: one file, but
`--accept` replaces the baseline wholesale and would erase them.

## Design

### 1. Path notes

- `tidy.Diagnostic` keeps its six fields and its equality. Notes are returned beside it:
  `parse_diagnostics` gains a companion that returns `dict[Diagnostic, list[tuple[Note, ...]]]`: per hit, each
  distinct path, a path being the `note:` lines that follow the warning up to the next warning or error.
- `tidy.py --json` output is unchanged (no `notes` key); the pre-push hook sees exactly what it sees today. Proof:
  `tidy.py --json` on KFP before and after, diagnostics compared field by field.
- `sweep.py` prints, under each new hit, its paths, indented: `    note: path:line:col: text`. With several paths,
  each is headed `  path 1 of N:`. They show in the task's terminal, where `path:line:col` is a link; the `$gcc`
  matcher only takes warning and error lines, so the Problems panel shows the hit without its notes.
- Every run also writes a **last-run file** beside the baseline (`<baseline name>.last.json`): each hit with its
  line, column and paths, plus the run's files, failures and time. The baseline format stays version 1 (keys and
  counts only); notes, whose line numbers go stale, live only in the last run. *(Builder check; Claude's call.)*

### 2. Rebuilt bugs

- `tidy/cases/` in dev-tools: one small self-contained `.cc` per case, plus `expected.toml` listing per case the
  expected result: `flagged = "<check>"` or `flagged = false` with a one-line reason (the blind spot).
- First cases: null dereference after a failed lookup; use-after-free; a leak of a local `new`; an uninitialised read;
  then the three real bugs rebuilt in miniature: `:539` (index equal to the array size after a `>` guard),
  `CopyTo` (allocation through a virtual clone, lost when a loop body is empty), PID on intermediates (a filter that
  rejects valid input: expected `flagged = false`, logic).
- A slow test (`tests/test_sweep_cases_wsl.py`) runs the sweep on `tidy/cases/` and compares each case with its
  expectation. A case that starts being flagged after an LLVM upgrade fails the test too, so the blind-spot list
  stays true.
- The cases compile against nothing from coresoftware (standard library only), so they need no package flags.

### 3. Per-package coverage

- `sweep.py --package offline/packages/trackreco` (any folder with a `Makefile.am`); default stays KFP.
- A package is every `.cc` in its folder (not subfolders). A `.cc` whose file name appears nowhere in the package's
  `Makefile.am` is **not built**: it is analysed and its hits judged like any other, but it is listed apart in the
  run output and the write-up ("not built: N files"), and a compile failure in it neither blocks the done-check nor
  makes `--accept` refuse (its baseline hits go to `not checked`, as for any failure). Trackreco has 4 such files
  today. *(Builder check; Brent's decision 2026-12-13.)*
- `compile_commands.py` gains the package's flags: every `-D<name>[=value]`, and every `-I` whose path starts with
  `$(OFFLINE_MAIN)`, `$(ROOTSYS)` or `$(OPT_SPHENIX)` (substituted from the stack), in the `AM_CPPFLAGS` of the
  package's `Makefile.am`, added to the generic flags. Trackreco needs `-I$(OFFLINE_MAIN)/include/ActsFatras`.
  Other `-I` forms are listed as "flag not understood" in the run's output, never dropped silently. Header filter =
  the package folder. *(Builder check; Claude's call.)*
- Baseline per package: `~/kfpcheck/tidy/<checkout>/sweep/<package path with / as __>.json`. The current KFP
  baseline moves there (a one-time rename, done by `sweep.py` when it finds the old file).
- `sweep.py --list-packages` prints each package folder with its last run: files, failed, hits, verdicts missing,
  done or not.

### 4. Audit and write-up

- Audit file per package, in the dev-tools repo (shareable, reviewed like code): `audit/<package path>.toml`. One
  entry per hit key: `file`, `check`, `message`, `count` (how many identical hits the verdict covers), `verdict`
  (`real` | `false-alarm` | `unsure`), `reason` (one line), `who`, `date`. When the count of a judged key grows, the
  entry shows "verdict needs re-check (count N → M)": a new copy is never judged silently. Brent writes verdicts by
  hand or asks Claude to draft them for his review. *(count: builder check; Claude's call.)*
- `sweep.py --write-up` (or a small `tidy/writeup.py`) generates `docs/sweep/write-up.md` from the last-run files of
  the checkout it is run in, and the audits (orphans and re-checks are judged against that checkout's last run;
  builder check, Claude's call): per package its done-check line, its blind spots, then each hit with path notes, verdict and reason;
  `real` first, then `unsure`, then `false-alarm`.
- On an LLVM upgrade, keys may change. The write-up lists audit entries that match no hit ("verdict needs re-check")
  and hits with no verdict; nothing is dropped silently. A verdict is carried over automatically only when file and
  check match and exactly one candidate exists; it is then marked `carried` until Brent confirms it.

### 5. More analyzers (outline only; its own design later)

- Static: try `-allow-enabling-analyzer-alpha-checkers` with `alpha.security.ArrayBoundV2` against the `:539` case;
  cppcheck as a second static tool. Each is judged by the rebuilt-bug suite: kept only if it flags a case nothing
  else does.
- Runtime: an ASan+UBSan build option for kfpcheck's new side (KFP has a job and a DST). Other packages only once a
  workload exists for them.

## Order

1 → 2 → 3 → 4, each its own plan; 5 after 4. 1 and 2 are the first plan: they make a single package's result
trustworthy before coverage grows.

Agreed with Brent 2026-12-13, after the first full sweep:
- Fix the tool issues in `audit/known-issues.md` first (header hits counted per including package before anything
  else), then audit the hits.
- 5 (runtime) is needed: the bugs found by hand on real data (vertex finder, streak filter, TPC clusterizer) are all
  blind spots of the static sweep (`tidy/cases/`).
- 6, later: a **report-only pre-push step** running the analyzer on the branch's changed `.cc` files and showing hits
  new against that package's baseline. It never refuses a push (the hooks' refusals stay the CI checks). Only after the
  baselines are audited and header hits are counted once, or every push would show other packages' header hits.
  Cost to measure first: about a minute for KFP's 11 files.

## Accepted risks

- **Unverified: packages compile with the generic include paths plus their defines.** 28 Makefile.am use
  `root-config --incdir`, 19 `$(OFFLINE_MAIN)/include`; Geant4 or Acts packages may need more. Check: the first
  `--package` run on g4detectors and trackreco, counting files that fail. If many fail, approach (b) (real compile
  commands) comes back.
- **Unverified: the CopyTo rebuild is not flagged.** Expected so from how the leak checker treats a virtual call into
  another file; the case's first run settles it.
- **Run time for the whole repo:** about 1 to 2 hours at KFP's rate (16 files in about 60 s on 16 cores); runtime
  tools later add a build and a job per package.
