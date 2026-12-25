# Runtime analyzer (cluster only)

**Status (2026-12-17): built.** Success item 3's list is written (section 8), and the `jets` rerun found its first bug.
Success items 1 and 2 (runtime cases on a node, a fully checked KFP run) still wait for a cluster run.

## Why

The static sweep doesn't see the bugs Brent found by hand on real data (vertex finder, streak filter, TPC clusterizer).
They are its blind spots in `csdebug/cases/`. A runtime analyzer runs a real reconstruction chain with runtime checks
compiled into the packages Brent names, then reports what fired, per package and per Fun4All module. The first use is
an exhaustive pass over the KFParticle production chain. Later uses are other chains, and later still one report
merged with the static sweep, with both run in parallel.

## Goals

- `csdebug runtime` runs on the cluster only (an sPHENIX node with the stack set up). Anywhere else it stops with one
  line naming what is missing, exit 2. Local runs may come later.
- You choose what is checked: `--package offline/packages/trackreco` (repeatable) or `--chain kfp` (the chain's
  package list).
- The checked packages are built from the coresoftware checkout with runtime checks, into the cache, and loaded ahead
  of the release's copies. Everything else is the release's.
- Every report is collected and nothing stops the run (the "no stop" design, Brent 2026-12-14). Reports are grouped
  by package, then by Fun4All module.
- Every package row says whether its checks were really active in that run, proven from the run, not from the list.
- Results go to the clone's gitignored `out/` folder, never into git. (Changed 2026-12-14 after the first cluster run:
  `~/.cache` sits in the home folder, whose quota is too small for the builds and runs.)

## Non-goals (for now)

- Local or macOS runs.
- ASan (use-after-free, leaks): a later pass of its own.
- A "stop" `_GLIBCXX_ASSERTIONS` pass (plain, the first failure aborts). Not needed (2026-12-14): the ubsan pass now
  carries the assertions in a no-stop form (`csdebug/runtime/csdebug_assert.h`, see "Next" item 1), so container
  bounds are checked across the whole run in the same build.
- Spreading runs over cluster batch jobs: single-node runs first.
- Building in RAM (Brent, 2026-12-14): later, the build folders go to memory (for example `/dev/shm` or the node's
  tmpfs) to cut disk writes, since this tool rebuilds packages for testing and throws the builds away. For now they
  go to the clone's `out/`. Open until then: which folder the nodes offer and its size limit, and whether the install
  (loaded by the run) stays in RAM too or is copied out.
- The merged static + runtime report: later, but the row format is shared now (below) so the merge needs no rework.
- Logic bugs (`filter_rejects_valid`, `cut_carries_over`, `flag_not_restored`): no runtime check can see valid code
  doing the wrong thing.

## Anti-goals

- "0 reports" shown for a package whose checks were not active.
- A report blamed on a package because of mismatched headers, without a label saying so.
- One noisy line filling the log or the disk (the runaway-test lesson, 2026-12-01). Only UBSan and the assertion
  handler reporting each place once meet this; nothing caps what a run writes.
- Output from real runs in the repository (group data rule; the scrub check enforces it).

## Constraints

- The stack's compiler (GCC 14) and the release: `SPHENIX_RELEASE` in `config.local.toml` (or in the file
  `CSDEBUG_CONFIG` names, which is then read instead) when set, otherwise the stack's newest `ana` release (resolved
  from the `release/ana` link). Set it there, by number, for repeatable comparisons; an environment variable of that
  name does not pin the release.
- Python standard library only.
- The fast suite (`-m "not stack"`, what CI runs) covers everything that doesn't need the cluster: the parsing,
  grouping, the setup check's messages and the chain files. It uses recorded report text.
- The production storage path in the copied macro stays as it is: it is already public in the sPHENIX macros
  repository (Brent, 2026-12-14).

## Approaches

1. **Rebuild each named package with its own autotools build, plus the check flags, into an install folder in the
   cache, put ahead of the release on the library path (picked).** It uses the build every package already has, so
   the libraries are complete. It costs a full package build per checked package, per pass.
2. Compile from the static sweep's compile commands and link the libraries ourselves. It would reuse the sweep's
   commands, but those have no link line and no ROOT dictionaries, so we would re-implement autotools, and break in
   ways that look like findings.
3. One sanitized build of the whole checkout with the stack's build script. That gives every package and no mixed
   builds, but costs hours per rebuild, and throws away the per-package choice Brent asked for.

## Design

### 1. The setup check

`csdebug runtime` refuses, exit 2 with one line per missing piece, unless all of these hold:
- the OS is Linux;
- the stack's setup script exists (`settings.setup_script`; `STACK = "none"` is refused);
- (removed 2026-12-17: the shell's own release; the tool sources its release itself, the newest `ana` by default).

The message says what to run (for example: source the setup script for the release).

### 2. Chains

There is one folder per chain at the repository root: `chains/<name>/`, which is easy to find and to swap.
`chains/kfp/` holds:
- `Fun4All_HF.C` and `HF_selections.C`: Brent's version of the macro with its values set. The values (the kappa
  lookup CSV for `doRescale`, the streaming-DST input) sit in one clearly marked block at the top of the macro, so
  they are easy to update (Brent, 2026-12-14). Brent supplies this version; until then the plan copies kfpcheck's
  macro and moves its `KFPCHECK_*` environment lookups into that block.
- `chain.toml`, which gives:
  - `macro`, the macro to run;
  - `packages`, the packages to rebuild for `--chain kfp`, in build order: `offline/packages/tpctrackreco`,
    `offline/packages/trackreco`, `offline/packages/tpc`, `offline/packages/PHGarfield`,
    `calibrations/tracking/NNScaleMap`, `offline/packages/globalvertex`, `offline/packages/CaloReco`,
    `offline/packages/KFParticle_sPHENIX` (Brent accepted this list, 2026-12-14). The base libraries (phool, fun4all,
    ffamodules, trackbase) are left off; their headers are still checked inside these packages. The builder
    confirms each path and the build order from the checkout;
  - `source`, where the macro came from, so drift can be noticed.

To swap the macro, you replace the file.

**Input:** streaming DSTs (`DST_STREAMING_EVENT`), so the whole chain runs: unpacking, clustering, seeding, fitting,
vertexing and KFParticle. **Conditions:** live CDB (no conditions file). Anything the command line gives after `--`
goes to the macro unchanged.

### 3. Header check (mixed builds; Brent accepted the risk, this is the mitigation)

Checked packages build from Brent's checkout, while every other library is the release's. Before building, compare
each header of every coresoftware package that a checked package includes with the release's installed copy under
`$OFFLINE_MAIN/include`. If any differ:
- the run still goes ahead, and its report opens with **MIXED: N headers differ from <release>**, naming them;
- every finding from a package that includes a differing header is marked *suspect: mixed headers*;
- a crash in a mixed run is reported as *crash: possibly a header mismatch*.

### 4. Build

There is one pass for now, **ubsan**, with its build and install folder under the clone's `out/`
(`out/<checkout>-<hash>/runtime/ubsan/{build,install}`). The folder is named per pass so the later passes sit beside it. It uses
`-fsanitize=undefined` (includes bounds and null), recoverable (`halt_on_error=0`), with `-g` and frame pointers so
stack traces are usable.

Each package is configured with `--prefix` set to that pass's install folder and built in the order given. A build
failure stops the run and names the package and the log.

### 5. Run

The run:
- puts the pass's `install/lib` first on `LD_LIBRARY_PATH`;
- sets the sanitizer options (stack traces on, log to the run folder);
- runs the chain macro through a small wrapper macro, which:
  - first loads a **canary**: a tiny library built in the same pass, with one known fault that must report. If it is
    missing, the run says the checks were not active;
  - at the end, records the file every loaded library came from.

### 6. Rows and status

**Where a report belongs:** a report in a checked package's file, or in a header that package installs, counts there
(header code against the header's package wherever it was compiled, exam Q1). Otherwise (an unchecked header, or
Eigen, Acts, ROOT) it goes to the first stack frame in a checked package: an unchecked `ActsGeometry.h` report with an
`ActsPropagator.cc` caller counts in `trackreco`. A libstdc++ assertion always uses the frames, as its own file is the
standard header. Only when no frame is in a checked package does it go to the **outside coresoftware** row.

**The module:** the module is the first `<Class>::process_event` (or `InitRun`/`End`) frame up the stack. It is
shown with the file and line where the report fired.

**Duplicates:** repeats are one row with a count. The key is the shared one from `csdebug/finding.py` (source, file,
check, message with line numbers normalised). The reader stops after 1 GiB of UBSan log text and says so if it hits
that cap. The cap limits what is read, not what a run writes to disk.

**Status per package**, one of:
- *checked*: its library was loaded from our install, and at least one of its modules ran;
- *loaded, no module seen running*: loaded from our install, but none of its modules was called on any event, read from
  Fun4All's per-module counts. The input decides which stages run, so "0 reports" must not hide a stage that never
  ran (my call, from the builder check);
- *headers only, via X*: not rebuilt, but its headers ran inside checked package X;
- *not checked*;
- *release copy loaded*: on the list, but the run loaded the release's library. This is an error in the summary.

### 7. Output

A run writes `out/<checkout>-<hash>/runtime/runs/<run-id>/`:
- the raw logs;
- `findings.json`: `csdebug/finding.py` findings with `source = "runtime"` and the stack frames as evidence. Beside
  them go the run's own fields: per finding, count, module, pass and suspect; per run, statuses, MIXED, canary and
  timing, in the way the sweep's last-run file adds its own;
- a terminal summary: one line per package with status and counts, then the outside row.

The static sweep's findings already use the same record, which is what makes the later merge possible.

### 8. Success (changed by the exam)

1. **Runtime cases:** the rebuilt cases in `csdebug/cases/` run under the ubsan pass, each with an expected runtime
   result, the same way `csdebug cases` works. The expected results are claims to be proven on the first run:
   - `null_after_check_*` and `null_return_unchecked`: ubsan (null);
   - `overflow_after_guard`: blind until ASan (GCC 14.2 emits no bounds check for an array that is the last member of
     its struct, so ubsan never sees it);
   - `streak_neighbor_wrap`: seen by the recoverable assertions (std::vector indexing);
   - `use_after_free`, `leak_on_early_return` and `clone_leak`: blind until ASan;
   - `uninit_read`: blind;
   - the logic bugs: blind by design.
2. **The chain:** in a KFP chain run, every listed package is *checked*, the canary reported, and no package is
   *release copy loaded*.
3. **Known bugs on this path:** Brent lists the real bugs he found that are still in the code this chain builds.
   This list is written into this document before the first chain run, so the target is fixed before the results
   come in.

   **Written 2026-12-14, after the first run (late; the risk below came true).** The presentation's bugs, as rebuilt
   in `csdebug/cases/` (each case names the code it rebuilds), checked against coresoftware master on 2026-12-14:

   | Bug | Package | Reached by the KFP chain? | Runtime check that can see it |
   |---|---|---|---|
   | `StreakSidebandFilter.cc:83`: neighbour index `size()` at phi bin 0 (a `std::array` row read one past its end) | jetbackground | no: the `jets` chain | Not UBSan (checked 2026-12-14 with the stack's GCC 14.2: `bounds` allows index `size()` when `operator[]` returns a reference). The first `jets` run can't confirm it: its package had no checks (see the note below the table). The recoverable assertions in the ubsan pass (`csdebug_assert.h`) report it and go on. Reached when a good-status phi-bin-0 OHCal tower has at least `minStreakTwrEne` (0.6 GeV): both neighbours are read before the `if`, so no beam background is needed. ASan misses it except in the last eta row (the read lands in the next row) |
   | `EventEvaluator.cc:539`: `>` for `>=`, writes one past a `new float[_maxNHits]` array | g4eval (simulation) | no | ASan only (a heap array: UBSan can't see its size); needs an event with 10000 hits |
   | `GlobalVertexMapv1::CopyTo`: clone leaked for a vertex with no sub-vertices | globalvertex (called from CaloEmbedding) | library loaded, function not called | ASan's leak check; needs the embedding chain |
   | PID on intermediates (KFParticle `usePID`) | KFParticle_sPHENIX | yes | none: a logic bug |
   | `PHSimpleVertexFinder`: loosened DCA cut kept for later crossings | trackreco | yes | none: a logic bug |
   | `TpcClusterizer.cc:1615`: alignment left off after a skipped laser event | tpc | yes | none: a logic bug |

   So the first KFP run could not have found any of them: that result
   is expected, not evidence the chain is clean. **Later found (2026-12-14): that run, and the first `jets` run, had no
   checks in the packages at all.** The stack's `config.site` overwrote the pass's `CXXFLAGS` and `LDFLAGS`, so only
   the canary (built apart) was instrumented. Fixed: the pass writes its own site file, and every installed library is
   checked for UBSan's handlers. Both chains have been rerun since, `jets` on 2026-12-14 (see "Next" below) and
   `kfp` on 2026-12-21. Finding the bugs above needs new passes and chains (see "Next" below).

### 9. Tests

- Fast suite:
  - report parsing (UBSan lines, stack frames) on recorded text;
  - the package, module and outside attribution;
  - de-duplication, and the reading cap (1 GiB read; not a limit on what a run writes);
  - the status rules;
  - the setup check's messages;
  - `chain.toml` loading;
  - the header-diff labelling on a temporary tree.
- `stack` tests, which run on the cluster: build the canary and one small package, and the runtime cases.

## Accepted risks

- **Mixed builds (Brent, exam A):** the checkout's headers may not match the release's. Mitigation: section 3.
  Check: the header diff runs before every build.
- **Unverified:** UBSan stack traces have readable names on the cluster (needs `-g` and a symbolizer on PATH). Check:
  the first canary run shows function names.
- **Unverified:** a recoverable UBSan check reports each source location once per process, which keeps noise down.
  Check: the first run, against the count column.
- **Inline functions that weren't inlined:** the call may bind to the release library's unchecked copy, so the same
  bug can report in one build and not another (exam Q1). This can't be controlled from outside the compiler, and is
  documented in the report's notes.
- **Success item 3 was written after the first run:** the plan was to fix the target before any results came in, but the
  list was written 2026-12-14, after the first cluster run. The risk came true (section 8).

## Next (proposed 2026-12-14, not yet decided)

To reach the bugs in success item 3, in order of cost:
1. **The `jets` chain** (built 2026-12-14: `chains/jets/`, the macros repository's calo jet production macro, which
   runs `StreakSidebandFilter`; only `jetbackground` rebuilt). Its first run had no
   checks in its package (the `config.site` problem above), so it says nothing. A small program
   confirmed UBSan can't see this read.
   **Done instead of a stop pass:** recoverable assertions in the ubsan pass. `-D_GLIBCXX_ASSERTIONS -include
   csdebug_assert.h` (C++ only) redefines `__glibcxx_assert` so a failed check calls `csdebug_assert_fail`
   (`assert_handler.cc`, `libcsdebug_assert.so`, linked into every checked package through `LIBS`). It writes one
   report per call site, in UBSan's format, to the run's `ubsan.assert`, and returns, so the run goes on. Proven on the
   stack (plain UBSan silent; plain assertions abort; this reports once and runs to the end); the stack test
   `test_assertions_report_and_go_on` keeps it. **Rerun with the checks really in the package (2026-12-14): found.**
   The assertion reports the `std::array<Tower, 64>::operator[]` read past the row from `StreakSidebandFilter::ApplyFilter`
   (through `BeamBackgroundFilterAndQA::ApplyFilters`), and UBSan reports its effect in the last eta row, where the read
   lands past the whole map: `StreakSidebandFilter.cc:212`, a `bool` (`tower.isGood`) holding a value that is not
   0 or 1, reached from the neighbour reads in `ApplyFilter`. The first real bug the tool finds.
   Note: `csdebug/cases/streak_neighbor_wrap.cc` rebuilds the bug with
   `std::vector`, but the real code uses `std::array`; the case should follow the real type (its static-sweep
   expectation must then be rechecked).
2. **An ASan pass** (heap bounds, use-after-free, leaks): sees `EventEvaluator.cc:539` and `CopyTo`, but needs ASan
   preloaded into `root.exe`, ROOT's own leak reports filtered, and the simulation and embedding chains.
3. **The logic bugs** are out of reach of any sanitizer; they need checks that know the intent (physics invariants
   or reference comparisons, as kfpcheck does).

## Left to the builder

- The CLI's exact option names beyond `--package`, `--chain` and the `--` pass-through.
- The optimisation level of the check builds (`-O1` or `-O2`), if both give usable stacks.
- How the wrapper macro records loaded libraries (ROOT's library list or `/proc/self/maps`).
- The terminal summary's layout.
