# Runtime analyzer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `csdebug runtime --chain kfp -- <macro args>`, run on the cluster from a coresoftware checkout, rebuilds the
chain's packages with UBSan, runs the KFP chain and reports every runtime error by package and Fun4All module, with
each package's checks proven active.

**Architecture:** A new package, `csdebug/runtime/`, has one module per stage:
- `setup` (the setup check and the chain files);
- `layout` (facts from `Makefile.am` and `configure.ac`, and the mixed-header check);
- `build` (autotools builds plus the canary);
- `report` (UBSan text to grouped findings);
- `run` (environment, statuses, output, CLI);
- `cases` (the runtime bug cases).

Everything except the actual builds and runs is pure and tested in the fast suite on recorded text.

**Tech Stack:** Python 3.12 standard library, pytest, the stack's GCC 14 with `-fsanitize=undefined`, ROOT/Fun4All
macros.

**Spec:** `docs/design/2026-12-14-runtime-analyzer-design.md`

## Status and rules for the implementer (read first; updated 2026-12-14)

**Done:** Tasks 1, 2, 3, 4, 4a, 5, 6, 7, 8, 9, F (F1–F15), G (G1–G12) and H (H1–H10). Their code is in `csdebug/runtime/` (`setup.py`, `layout.py`, `build.py`,
`run.py`, `canary.cc`, `csdebug_assert.h`, `assert_handler.cc`), `chains/kfp/` and `chains/jets/`. **Where this
plan's text for a done task differs from the code, the code wins**: it was changed on purpose (F1–F15, Task 2 built
without a `[modules]` table, and Brent's additions below). Read those files and `audit/known-issues.md` (its runtime
sections) before starting; do not rebuild them.

**Added by Brent after the first cluster runs (2026-12-14), not in any task below:**
- **`config.site`:** the stack's site file set `CXXFLAGS`/`LDFLAGS` outright, so packages were built without the
  checks. The pass now writes its own `config.site` (`build.site_text`, `build.write_site`: the stack's, then the
  pass's flags) and `build_env` points `CONFIG_SITE` at it. `build.check_instrumented` stops the build when an
  installed library has no `__ubsan_handle_*` symbol. **Every cluster run before this fix checked nothing; redo them.**
- **Recoverable libstdc++ assertions in the ubsan pass:** UBSan can't see a `std::array`/`std::vector` read one past
  the end through `operator[]` (tested with the stack's GCC 14.2). `-D_GLIBCXX_ASSERTIONS -include csdebug_assert.h`
  (`build.assert_flags`) turns each failed check into a call to `csdebug_assert_fail` (`assert_handler.cc`, built by
  `build.build_assert_handler` into `libcsdebug_assert.so` before the packages; every package links it through `LIBS`).
  It writes one UBSan-format report per call site to `$CSDEBUG_ASSERT_LOG` (`<run>/ubsan.assert`) and returns. The
  run summary counts them (`libstdc++ assertion` in the message).
- **The `jets` chain** (`chains/jets/`): the macros repository's calo jet production macro, rebuilding only
  `jetbackground`. It is the target for the first real bug: `StreakSidebandFilter.cc:83`, which the assertions
  should report on beam-background events.

**Left (updated 2026-12-17):** no tasks; the cluster checks under "After the last task". Tasks 7 and 8 were CodeRabbit's fourth
review of PR #4 plus what the review of Task 4 left open.

**Who does what (Brent, 2026-12-17):** smaller Claude models implement one task each from its text here, the Opus
session plans and reviews every staged diff, and CodeRabbit reviews the pushed branch. So a task's text must be enough
on its own, and its state lives in this file and the ledger, not in a conversation.

**Rules:**
- Never commit. End each task with its files staged by path (`git add -- <paths>`); Brent reviews the staged diff in
  his editor and commits.
- No real data in the repository: no output, counts, file names or logs copied from a real run, no BNL access
  details. Test text is written by hand in the real format. The production path in the macro is allowed.
- Test first: write the task's tests, run them and see them fail, then implement.
- Fast checks before staging, from the repository root in Linux or WSL (the `.venv` is a Linux venv):
  `.venv/bin/python -m pytest -q -m "not stack"`, `.venv/bin/ruff check . && .venv/bin/ruff format --check .`,
  `git ls-files -co --exclude-standard -z | xargs -0 .venv/bin/csdebug scrub`. All must pass; report the timings.
  Wrap pytest in `timeout 300`.
- Tests marked `stack` run only on an sPHENIX EL9 node; off it they skip. Nothing here can check a build or a run:
  say so rather than claim it works.
- Python 3.12 standard library only; no new dependencies.
- Tests on the cluster: source the stack's `sphenix_setup.sh -n <release>`, then `unset PYTHONPATH` (the stack's
  breaks pytest's start), then activate `.venv`.
- Type check before staging too: `.venv/bin/basedpyright` (settings in `pyrightconfig.json`); 0 errors.

**Later, not in this plan:** building in RAM to cut disk writes (see the design's Non-goals). Keep every build
path going through `build.pass_dir` so that move stays a one-place change.

## Global Constraints

- Cluster only. Off the cluster, exit 2 with one line per missing piece.
- One pass for now, `ubsan`: `-fsanitize=undefined -fno-omit-frame-pointer -g -O1`, plus for C++
  `-D_GLIBCXX_ASSERTIONS -include csdebug_assert.h` (recoverable assertions), through the pass's `config.site`.
  Recoverable. `UBSAN_OPTIONS=print_stacktrace=1:halt_on_error=0:log_path=<run>/ubsan`;
  `CSDEBUG_ASSERT_LOG=<run>/ubsan.assert`.
- Results in the clone's gitignored `out/<checkout>-<hash>/runtime/` (`build.pass_dir(checkout).parent`), never
  committed (F15: the cluster's home quota is too small for `~/.cache`).
- Findings are `csdebug.finding.Finding` with `source = "runtime"`, `check = "ubsan"` and the stack frames as evidence
  (one path of `Note`s).
- The `kfp` chain's packages, in order: `offline/packages/tpctrackreco`, `offline/packages/trackreco`,
  `offline/packages/tpc`, `offline/packages/PHGarfield`, `calibrations/tracking/NNScaleMap`,
  `offline/packages/globalvertex`, `offline/packages/CaloReco`, `offline/packages/KFParticle_sPHENIX`.
- Input: streaming DSTs. Conditions: live CDB. The macro's values go in one marked block at its top.
- Exit codes:
  - 0: the run finished and the checks were proven active;
  - 1: it ran, but the canary was missing or a listed package loaded the release copy;
  - 2: it could not run (setup, build or chain file).
- Fast tests (`-m "not stack"`) never need the stack. Cluster tests are marked `stack`.
- Each task is written and left staged, by path; Brent reviews the staged diff in his editor. Never commit.

## Review Focus

1. **Hex addresses in UBSan messages** ("misaligned address 0x7ffd…"): would make every repeat a new finding. The
   message is normalised at parse time (Task 1).
2. **Header reports through installed copies:** a report's file is often `<install>/include/<dir>/x.h` or
   `$OFFLINE_MAIN/include/<dir>/x.h`, not a checkout path. It must map back to the header's package, not "outside"
   (Task 1, using Task 2's install map).
3. **The macro exits early** (`gSystem->Exit(1)` before the end block): no `CSDEBUG_LIB` lines are printed. Every
   listed package must then read *unknown*, never *checked* (Task 5).
4. **A chain file naming a package twice, or a path without `Makefile.am`:** refused with the name, before any build
   (Task 2).
5. **A crash** (the run killed by a signal): the summary says so, plus "possibly a header mismatch" when MIXED, and
   the findings so far are still written (Task 5).
6. **An assertion report's own location is a libstdc++ header** (`.../c++/14.2.0/array:208:1`), and its frames in
   package libraries read `<null>` with `(module+offset)`. It must still land in the package whose code made the
   call (the first frame in a checked package), not in "outside" (Task 1).

## Execution order (Brent, 2026-12-14: results sooner)

**Milestone 1, the first cluster run:** Task 2 → Task 3 → Task 4a → Task F (F1–F5) → Brent runs it on a node.
(Done early at Brent's request for the rerun: F6–F14, and F15 from the first run.)

**Milestone 2:** Task 1 (its synthetic test text shaped like the first run's real reports, never copied from them) →
Task 4 (the full version, replacing 4a's summary) → Task 5 → Task 6.

For this plan, Brent reviews each task's staged diff in his editor instead of approving it in chat first.

### Task 4a: The thin run (Milestone 1)

**Done.** `run.py` has `run_env`, `loaded_libs`, `where_loaded`, `first_summary`, `_read_logs` (1 GiB cap) and
`main`. Task 4 replaces `first_summary` and keeps the rest.

**Files:**
- Create: `csdebug/runtime/run.py` (first version), `csdebug/runtime/__init__.py` (`main = run.main`)
- Modify: `csdebug/cli.py` (`SUBCOMMANDS["runtime"]`), `tests/test_cli.py` (the list check gains `"runtime"`)
- Create: `chains/README.md` gains a short "first run" note
- Test: `tests/test_runtime_run.py`

**Interfaces:** `run_env` and `loaded_libs` exactly as in Task 4 (Task 4 keeps them), plus `main(argv) -> int`.

- [x] **Step 1: Write the failing tests.**
  - `test_run_env`, as in Task 4.
  - `test_loaded_libs`: `CSDEBUG_LIB` lines are read; with none printed, the result is `None`.
  - `test_off_cluster_exit_2`, as in Task 4.
- [x] **Step 2: Run them and watch them fail.**
- [x] **Step 3: Implement.**
  - The same arguments and order as Task 4, steps 1–7.
  - Then it prints:
    - the run folder;
    - the number of `ubsan.*` files and of `runtime error:` lines across them;
    - whether a `canary.cc` report is present;
    - for each listed package's libraries, whether they loaded from the install, from the release, or not at all
      (`layout.libraries` plus `loaded_libs`).
  - Exit 0 when the canary fired and nothing loaded from the release; otherwise 1. Exit 2 when it could not run.
- [x] **Step 4: Run them and see them pass,** then the fast suite and ruff.
- [x] **Step 5: Stage** the files above.

### Task F: CodeRabbit's findings on PR #4 (marked for correction, 2026-12-14)

The CodeRabbit GitHub app left 14 comments on PR #4. All 14 were checked against the code. Two that Claude first
judged unreachable (F12, F13) were found real by the blind second check, because `Fun4All_HF.C:536` sets
`output_dir = outDir`. Each fix comes with a test where there is Python to test; the macro fixes are checked by
reading, and by the first cluster run.

**Before the first cluster run** (they break or mislead that run):
- [x] **F1** `tests/test_runtime_build_stack.py:46`: the frame regex can't match a demangled
  `(anonymous namespace)::csdebug_canary()` (it contains a space), so the canary test fails on a node even when the
  stacks are readable. Fix: allow spaces in the function field, within one line.
- [x] **F2** `csdebug/runtime/build.py:72`: `install/` is never reset, so a package rebuilt by an earlier run (for
  example an extra `--package`) stays ahead of the release in later runs. Fix: a fresh `install/` once per
  invocation, before the canary. Test: a stale file in `install/` is gone after the reset.
- [x] **F3** `chains/README.md:31`: ROOT runs in the run folder, so relative paths in the values block resolve there.
  Fix: say "absolute paths" in the values block's comment and in the README.
- [x] **F4** `chains/kfp/Fun4All_HF.C:160`: no input (an empty values block, no argument) ends with `Exit(0)`.
  Fix: `Exit(1)` with "pass an input or set csdebugInputList".
- [x] **F5** `csdebug/runtime/run.py:121`: a bad `config.local.toml` (an unknown key, invalid TOML) gives a
  traceback, because `load_config` sits outside the error handling. Fix: move it inside, one line and exit 2. Test:
  an unknown key gives exit 2 and no traceback.

**Before Milestone 2:**
- [x] **F6** `csdebug/runtime/build.py:60`: a build step's timeout kills only `make` itself, so its children keep
  writing. Fix: start each step in its own process group and kill the group on timeout. Test: a step whose child
  sleeps past the timeout leaves no running child.
- [x] **F7** `csdebug/runtime/layout.py:11`: the mixed-header check misses bare includes (`<Top.h>` from
  `include_HEADERS`) and quoted sibling includes (`"B.h"` inside an unchecked header), so a differing header gets no
  MIXED label. Fix: match bare installed names, and resolve quoted names next to the including header. Tests: both
  cases are reported.

**The macro** (inherited from kfpcheck's copy. If Brent swaps in his own macro, re-check these against it):
- [x] **F8** `Fun4All_HF.C:152`: a path containing both `.list` and `.root` (`/data/archive.root/streams.list`)
  takes both input branches. Fix: choose by the final extension only.
- [x] **F9** `Fun4All_HF.C:74`: the DST type is matched against the whole path, so a folder name such as
  `DST_COMBINED/` can turn on the wrong stages. Fix: match the file's basename.
- [x] **F10** `Fun4All_HF.C:352`: a streaming DST whose name has no known run species skips the TPC unpackers, yet
  registers the TPC stages after them. Fix: `Exit(1)` naming the file when unpacking is needed and the species is
  unknown.
- [x] **F11** `Fun4All_HF.C:546`: the `KFPCHECK_SCENARIO` hook runs after the kappa-CSV check and the NNScaleMap
  registration, so a scenario can't turn `doRescale` off. csdebug never sets this variable. Fix: remove the
  kfpcheck-only scenario hook from this copy.
- [x] **F12** `HF_selections.C:223`: an `outDir` without a trailing slash (`/tmp/results`) gives
  `/tmp/resultspipi_reco/`. Fix: join as a path.
- [x] **F13** `HF_selections.C:228` and `:969-970`: `mkdir -p` and `mv` go through the shell, so an `outDir` with a
  space is split. Fix: `gSystem->mkdir(dir, true)` and `gSystem->Rename`, which also takes the shell out.
- [x] **F14** `HF_selections.C:228` and the end of `end_kfparticle`: a failed directory creation or final move is
  ignored, and the macro still prints `Finished` and exits 0. Fix: check both, print the source and destination, and
  exit 1.

**From the first cluster run** (Brent, 2026-12-14):
- [x] **F15** `csdebug/runtime/build.py` `pass_dir`: builds and runs went to `~/.cache/csdebug/`, in the home
  folder, whose quota is too small for them. Fix: the clone's gitignored `out/<checkout>-<hash>/runtime/`. Tests:
  `pass_dir` is under `out/`, and `out/` is in `.gitignore`.

**CodeRabbit's second review of PR #4 (2026-12-14), all 12 checked and fixed:**
- [x] **G1** `build._steps`: Ctrl-C left the step (own session) running. Now kills its group and re-raises. Test:
  `test_interrupt_stops_the_whole_step`.
- [x] **G2** `layout.differing_headers`: a quoted name in a header with no sibling now falls back to the include root.
  Test: `test_quoted_include_falls_back_to_include_root`.
- [x] **G3** `run.where_loaded`/`first_summary`: a library loaded from both the install and the release reads "both
  ... not proven checked", and a package with no libraries in its `Makefile.am` reads "unknown"; both exit 1.
- [x] **G4** `run.checkout_lock`: one run per checkout (`flock` on `<pass folder>/lock`), held through build and run.
- [x] **G5–G8** `chains/jets`: the macro reads the list itself (a last line without a newline was dropped by
  `AddListFile`), fails on an empty list, a missing listed file, or a first name without `-<run>-<segment>.`; p+p
  now runs `NoBkgdSubJetReco()` with unsubtracted QA, as the macros repository's p+p macro (README updated).
- [x] **G9–G10** `chains/kfp/Fun4All_HF.C`: run species and list grouping read the file name only.
- [x] **G11–G12** `chains/kfp/HF_selections.C`: an existing output folder is accepted on rerun; a produced file is
  moved whenever it exists (not only when readable). Not done: keeping an earlier failed attempt's files apart.

**Task 1, done 2026-12-14** (`csdebug/runtime/report.py`, `tests/test_runtime_report.py`, `tests/data/ubsan-sample.txt`,
made-up paths in the real shape). Rulings, where it differs from the task text below:
- **Noise is counted, not dropped:** `quiet(reports) -> (kept, Counter[rule name])`, rules in `report.NOISE`: the
  canary, and `phool getClass cast` (`getClass.h` static_casts every I/O node to `PHIODataNode<TObject>` on purpose;
  the vptr check reports that cast and the member call after it at every `getClass` of an I/O node). A new noise rule needs a reason in its `why`.
- **Placement is general, not only for assertions:** a report outside every checked package lands at its first frame
  in one (a null pointer used inside a release header is the caller's). Assertions always skip their own location.
- **Also normalised:** `load of value N` (the garbage read changes run to run).
- **Frames:** `in <null> (module+0x...)`, `(<unknown module>)` with no `in`, and a trailing `(BuildId: ...)` parse;
  the vptr check's memory dump and notes are skipped. `<null>` frames are not named with `addr2line` yet.
- **Assertion placement is one frame short:** `assert_handler.cc` prints only the innermost name of each return
  address, so an accessor inlined into the call site hides the call site's own line (the jets run placed the streak
  read at `BeamBackgroundFilterAndQA.cc:362`, the virtual call, not `StreakSidebandFilter.cc:103`). Not fixed; two
  ways: `addr2line -i` when the logs are read (`audit/known-issues.md`), or print every frame
  `__sanitizer_symbolize_pc` writes (compiler-rt writes the inlined chain as NUL-separated strings; unchecked for the
  stack's GCC 14 libsanitizer). When it is fixed, the jetbackground audit entry's file moves (an orphan then says so).

**CodeRabbit's third review of PR #4 (2026-12-14), on d8e0f8d:**
- [x] **H1** both macros: a run aborted by a module (`ABORTRUN`) exited 0. CodeRabbit's fix (exit 1 on any nonzero
  `run()`) was wrong: `run()` returns -1 when the input is used up, so every full run (`nEvents = 0`) would exit 1
  (checked blind by a second reader). Applied: exit 1 only on `Fun4AllReturnCodes::ABORTRUN`.
- [x] **H2** `assert_handler.cc`: the dedupe key was one return address, so with an out-of-line accessor (-O0) every
  call site through it shared one report. Key now the two return addresses above the handler.
- [x] **H3** `layout._makefile`: a `#` comment's words were read as library names. Comments are cut after joining
  continuations, as make does. Test: `test_libraries_ignore_makefile_comments`.
- [x] **H4** `layout._sources`, `sweep.packages`: a checkout under a hidden folder (`/tmp/.work/co`) had every file
  skipped. Hidden folders are now checked inside the checkout only. Tests: `test_differing_headers_under_a_hidden_ancestor`,
  `test_packages_under_a_hidden_ancestor`.
- [x] **H5** `run.main`: the run folder, `root.log`, a missing `root.exe` and the log reads gave a traceback; now
  exit 2 with the error. Test: `test_run_stage_errors_exit_2`.
- [x] **H6** `requirements-dev.txt`: the Node wheel basedpyright needs has macOS 13 and later only. README says so.
- [x] **H7** `test_timeout_stops_the_whole_step`: its child env now passes `LD_LIBRARY_PATH` (the cluster's Python
  needs it to start).
- [x] **H8** (architecture) a second run sharing the install: already fixed by G4 (the lock is held through the ROOT
  run) and G1 (Ctrl-C stops the build step).
- [x] **H9** (architecture) paths written into `config.site` (shell source): `write_site` refuses a path with `"`,
  `$`, a backquote, a backslash or a newline. Test: `test_site_refuses_shell_text_in_paths`.
- [x] **H10** (architecture) two runs in one second sharing a run folder: not possible under G4's lock; a clash
  would now exit 2 (H5).

**CodeRabbit's fourth review of PR #4 (2026-12-15), on 41325d5:** 17 inline findings and 1 architecture finding, each
checked against the code on 2026-12-17. Fixed in Task 7 (Python and the handler) and Task 8 (macros and docs), except:
- *Refuted:* `HF_selections.C:635`, `:738` ("pass the decay-length bound to `setDecayTimeRange_XY`"): both lines already
  pass `unused_cuts_setDecayTimeRange_XY_min`.
- *Not applicable:* `requirements-dev.txt` on glibc 2.17: the stack needs EL9 (glibc 2.34). The file's header now says
  glibc 2.28 or later (Task 8).
- *Documented, not coded:* two checkouts given the same `outDir` (architecture): the default `./` is the run's own
  folder, so it takes a hand-picked shared folder. The README says to use one folder per run (Task 8).

---

### Task 1: UBSan reports to grouped findings

**Files:**
- Create: `csdebug/runtime/__init__.py` (empty for now), `csdebug/runtime/report.py`
- Test: `tests/test_runtime_report.py`, `tests/data/ubsan-sample.txt` (synthetic report text written for the test;
  no real-run output)

**Interfaces:**
- Consumes: `csdebug.clang_tidy.Note(path, line, col, message)`, `csdebug.finding.Finding`.
- Produces:
  - `Report(file: str, line: int, col: int, message: str, frames: tuple[Note, ...])` (frozen dataclass; a frame's
    `message` is the function name, `path` "" when the frame has no file);
  - `parse_ubsan(text: str) -> list[Report]`;
  - `package_of(path: str, roots: Roots) -> str | None`, where `Roots(checkout: str, packages: list[str],
    installed: dict[str, str])` and `installed` maps `"<dir>/<name>.h"` to its package (from Task 2);
  - `module_of(frames: tuple[Note, ...]) -> str` (`""` when none);
  - `Row(finding: Finding, package: str | None, count: int, modules: tuple[str, ...], suspect: bool)`;
  - `group(reports: list[Report], roots: Roots, suspect_packages: set[str]) -> list[Row]`.

- [ ] **Step 0: Write `tests/data/ubsan-sample.txt` by hand** (needs Brent's first cluster run output to copy the
  *format* from, never its content). Real UBSan log shape, one report:
  ```
  /x/co/offline/packages/trackreco/A.cc:12:5: runtime error: load of null pointer of type 'int'
      #0 0x4f1 in PHSimpleVertexFinder::process_event(PHCompositeNode*) /x/co/offline/packages/trackreco/A.cc:12:5
      #1 0x9a0 in Fun4AllServer::process_event() (/opt/lib/libfun4all.so+0x9a0)
  ```
  Include, with made-up paths under `/x/co` (checkout), `/x/install` and `/x/offline_main`: the report above; a
  report in an installed header (`/x/install/include/trackbase/TrkrDefs.h`); one in Eigen under `/cvmfs/...`; one
  whose message has a `0x...` address; the canary's report from `canary.cc`; and a frame inside the canary's
  `(anonymous namespace)`; and an **assertion report** in `assert_handler.cc`'s format, for example
  ```
  /x/gcc/include/c++/14.2.0/array:208:1: runtime error: libstdc++ assertion '__n < this->size()' failed in constexpr std::array<_Tp, _Nm>::reference std::array<_Tp, _Nm>::operator[](size_type) [...]
      #0 0x7f01 in <null> (/x/install/lib/libjetbackground.so+0x1a2b3)
      #1 0x7f02 in StreakSidebandFilter::ApplyFilter(...) /x/co/offline/packages/jetbackground/StreakSidebandFilter.cc:102
  ```
  (read `assert_handler.cc` for the exact frame format). If the real output differs from this shape (frame layout,
  `SUMMARY:` lines), follow the real shape and note the difference in the ledger.
- [ ] **Step 1: Write the failing tests.**
  - `test_parse_line_and_frames`: a report line `/x/co/offline/packages/trackreco/A.cc:12:5: runtime error: load of null pointer of type 'int'`,
    then frames `#0 0x4f1 in PHSimpleVertexFinder::process_event(PHCompositeNode*) /x/co/offline/packages/trackreco/A.cc:12:5`
    and `#1 0x9a0 in Fun4AllServer::process_event() (/opt/lib/libfun4all.so+0x9a0)`, gives one `Report` with
    `line == 12` and two frames, the second with `path == ""`.
  - `test_addresses_normalised`: two reports at the same place whose messages differ only in `0x…` addresses give
    equal messages containing `0xADDR`.
  - `test_package_from_checkout_install_and_release`: `package_of` gives `"offline/packages/trackbase"` for:
    - `<checkout>/offline/packages/trackbase/TrkrDefs.h`;
    - `<install>/include/trackbase/TrkrDefs.h`;
    - `<OFFLINE_MAIN>/include/trackbase/TrkrDefs.h`.

    It gives `None` for `/cvmfs/.../Eigen/src/Core/Block.h`. Roots carries
    `installed = {"trackbase/TrkrDefs.h": "offline/packages/trackbase"}`; the match is on the last two path parts
    after an `include/`.
  - `test_module_is_first_process_event_frame`: frames for `TrkrDefs::foo`, `PHSimpleVertexFinder::process_event`
    and `Fun4AllServer::process_event` give `"PHSimpleVertexFinder"`. Frames with no SubsysReco method give `""`.
  - `test_group_counts_repeats`: 300 copies of one report give one `Row` with `count == 300`. Its finding has
    `source == "runtime"` and `check == "ubsan"`, and its file is checkout-relative.
  - `test_outside_row`: an Eigen report gives `package is None`.
  - `test_suspect_marked`: a report whose package is in `suspect_packages` gives `suspect is True`.
  - `test_assertion_placed_at_package_frame`: the assertion report above gives a row with package
    `offline/packages/jetbackground`, file `offline/packages/jetbackground/StreakSidebandFilter.cc`, line 102,
    `check == "assert"`, and the message keeps `libstdc++ assertion '__n < this->size()'`.
  - `test_unnamed_frame_kept`: a `<null> (/x/install/lib/libjetbackground.so+0x1a2b3)` frame parses with
    `path == ""` and the module and offset kept in its `message`, so it can be named later with `addr2line`.
- [ ] **Step 2: Run them and watch them fail.** Run `.venv/bin/python -m pytest -q tests/test_runtime_report.py`.
  Expected: FAIL, because the module doesn't exist yet.
- [ ] **Step 3: Implement `report.py`.**
  - Line pattern: `^(?P<path>.+?):(?P<line>\d+):(?P<col>\d+): runtime error: (?P<message>.*)$`.
  - Frame pattern: `^\s*#\d+ 0x[0-9a-f]+ in (?P<func>.+?) (?:(?P<path>/\S+?):(?P<line>\d+)(?::(?P<col>\d+))?|\(.*\))$`.
  - Normalise `0x[0-9a-fA-F]+` to `0xADDR` in the message.
  - The module pattern: `(\w+)::(process_event|InitRun|End)\(`.
  - **Assertion reports** (message starts `libstdc++ assertion`): `check = "assert"`, and the finding's place is
    the first frame whose path is in a checked package (else the first frame with a path in the checkout, else the
    header line, which then reads as "outside"). Naming `<null>` frames with `addr2line -f -C -i -e <module>
    <offset - 1>` is optional here; if left out, say so in the ledger.
  - Key the grouping on `Finding.key`.
  - Each row keeps the first report's frames as its evidence and collects the distinct modules, sorted.
- [ ] **Step 4: Run them and see them pass.** Run the same command, then `ruff check . && ruff format --check .`.
  Expected: PASS, clean.
- [ ] **Step 5: Stage.** `git add -- csdebug/runtime/__init__.py csdebug/runtime/report.py tests/test_runtime_report.py tests/data/ubsan-sample.txt`

### Task 2: Chains, setup check and package layout

**Done.** Built differently from the text below in these ways (the code is the reference):
- `Chain(name, folder, macro, packages, source)`: no `modules` field and no `[modules]` table. Task 4 maps a module
  to its package by its class instead (see Task 4).
- `setup_problems(system, config, env, exists=..., os_release=None)` also checks the host is EL with the stack's
  major version (`host_problem`).
- `layout` also has `include_dir`, `header_owners(checkout, packages) -> dict[str, str]` ("<dir>/<name>.h" →
  package) and follows bare and quoted sibling includes (F7).

**Files:**
- Create: `csdebug/runtime/setup.py`, `csdebug/runtime/layout.py`
- Create: `chains/README.md`, `chains/kfp/chain.toml`, `chains/kfp/Fun4All_HF.C`, `chains/kfp/HF_selections.C`
- Test: `tests/test_runtime_setup.py`, `tests/test_runtime_layout.py`

**Interfaces:**
- Consumes: `csdebug.settings` (`load_config`, `setup_script`, `release`).
- Produces:
  - `setup.CHAINS: Path`;
  - `Chain(name: str, folder: Path, macro: Path, packages: tuple[str, ...], modules: dict[str, str], source: str)`,
    where `modules` maps a Fun4All module name to its package;
  - `setup.load_chain(name: str, checkout: Path, root: Path = CHAINS) -> Chain`, which raises `ValueError` naming
    the problem;
  - `setup.setup_problems(system: str, config: dict[str, str], env: Mapping[str, str], exists=os.path.exists) -> list[str]`;
  - `layout.installed_headers(checkout: Path, package: str) -> dict[str, Path]` (`"<dir>/<name>.h"`, or `"<name>.h"`
    for `include_HEADERS`, mapped to the checkout file);
  - `layout.libraries(checkout: Path, package: str) -> list[str]` (`lib_LTLIBRARIES` names without `.la`, for
    example `libtrackreco`);
  - `layout.differing_headers(checkout: Path, checked: list[str], packages: list[str], release_include: Path) -> list[str]`.

- [x] **Step 1: Write the failing tests** (temporary trees, no stack).
  - `test_off_cluster_problems`: `setup_problems("Darwin", {}, {}, exists=lambda p: False)` names the OS, the
    missing setup script and the missing `$OFFLINE_MAIN`.
  - `test_stack_none_refused`: with `{"STACK": "none"}`, the result has a line containing `STACK = "none"`.
  - `test_release_mismatch`: an env whose `OFFLINE_MAIN` names another release gives a line naming both releases.
  - `test_all_present_is_empty`.
  - `test_load_kfp_chain`: the real `chains/kfp/chain.toml` loads against a temporary checkout that has those 8
    `Makefile.am` files. Its packages equal the Global Constraints list, in order.
  - `test_chain_duplicate_or_missing_package`: each case raises `ValueError` naming the package.
  - `test_installed_headers_pkgincludedir`: `pkgincludedir = $(includedir)/trackbase` plus `pkginclude_HEADERS = TrkrDefs.h`
    maps `"trackbase/TrkrDefs.h"`. Without `pkgincludedir`, the `AC_INIT([name], …)` of the package's
    `configure.ac` names the dir.
  - `test_libraries`: `lib_LTLIBRARIES = libtrackreco.la libtrackreco_io.la` gives both names.
  - `test_differing_headers_follows_includes`: a checked package `.cc` includes `<trackbase/A.h>`, whose checkout
    copy includes `<trackbase/B.h>`. B differs from the release copy and A doesn't, so the result is
    `["trackbase/B.h"]`. A header missing from the release counts as differing. Headers of checked packages are
    never compared.
- [x] **Step 2: Run them and watch them fail.** Run
  `.venv/bin/python -m pytest -q tests/test_runtime_setup.py tests/test_runtime_layout.py`. Expected: FAIL.
- [x] **Step 3: Implement both modules and the chain files.**
  - **`setup_problems`:** checks, in this order:
    1. the OS is Linux;
    2. there is a setup script (`STACK` is not "none");
    3. the script exists;
    4. `$OFFLINE_MAIN` is set and starts with the stack folder;
    5. `$OFFLINE_MAIN` contains `/<release>/`.

    Each failure is one line saying what to do.
  - **`load_chain`:** reads TOML keys `macro`, `packages`, `source` and the `[modules]` table. It checks each package
    has a `Makefile.am` in the checkout, with no duplicates.
  - **`layout`:** reads `Makefile.am` text with simple line patterns (joining `\` continuations). Includes are
    followed with `#include [<"]([^>"]+/[^>"]+)[>"]`, recursively through checkout headers, with a visited set.
  - **`chains/kfp/`:**
    - copy kfpcheck's `macros/Fun4All_HF.C` and `HF_selections.C`;
    - add one marked block at the top (`// ---- values: edit here ----`) holding the kappa CSV path and the input
      list, replacing the `KFPCHECK_KAPPA_CSV` lookup. Leave `KFPCHECK_CONDITIONS` unset, which means live CDB;
    - add two marked `// ---- csdebug ----` blocks: one at the start that loads `$CSDEBUG_CANARY` when set, and one
      just before the final `gSystem->Exit(0)` that prints `CSDEBUG_LIB <path>` for every loaded library, then
      calls `se->PrintTimer()`.
    - **`chain.toml`:**
      - `packages`: the Global Constraints list;
      - `source`: the kfpcheck path and commit;
      - `[modules]`: every module the macro registers, mapped to its package, read from the macro and checked
        against the checkout.
    - **`chains/README.md`:** what each file is, how to swap the macro (keep both csdebug blocks), and how to add a
      chain.
- [x] **Step 4: Run them and see them pass.** Run the same command, then ruff, then
  `git ls-files -co --exclude-standard -z | xargs -0 .venv/bin/csdebug scrub`.
  Expected: PASS, clean. The scrub passes on the macro: its production path is allowed (Brent, 2026-12-14).
- [x] **Step 5: Stage.** `git add -- csdebug/runtime/setup.py csdebug/runtime/layout.py chains tests/test_runtime_setup.py tests/test_runtime_layout.py`

### Task 3: Build (packages and canary)

**Done.** Since built: `pass_dir` is under the clone's `out/` (F15); `reset_install(folder)` empties `install/` each
run (F2); a step timeout kills the whole process group (F6); `CANARY_FRAME` matches the canary's stack frame (F1);
and Brent's `config.site`, `check_instrumented` and recoverable assertions (see the Status section).

**Files:**
- Create: `csdebug/runtime/build.py`, `csdebug/runtime/canary.cc`
- Test: `tests/test_runtime_build.py` (fast), `tests/test_runtime_build_stack.py` (`stack`)

**Interfaces:**
- Consumes: `csdebug.compile_commands.out_dir`, `csdebug.stack.stack_env`.
- Produces:
  - `PASS = "ubsan"`, `CXXFLAGS = "-fsanitize=undefined -fno-omit-frame-pointer -g -O1"`,
    `LDFLAGS = "-fsanitize=undefined"`;
  - `pass_dir(checkout: Path) -> Path` (`settings.ROOT / "out" / out_dir(checkout).name / "runtime" / PASS`, holding
    `build/`, `install/` and `logs/`);
  - `build_env(env: Mapping[str, str], install: Path) -> dict[str, str]`;
  - `class BuildError(Exception)` (package and log path in the message);
  - `build_package(checkout: Path, package: str, folder: Path, env: Mapping[str, str], jobs: int) -> None`;
  - `build_canary(folder: Path, env: Mapping[str, str]) -> Path` (the built `libcsdebug_canary.so`);
  - `CANARY_FILE = "canary.cc"`.

- [x] **Step 1: Write the failing fast tests.**
  - `test_build_env_flags_and_paths`: `CXXFLAGS`, `CFLAGS` and `LDFLAGS` carry the pass flags. `LD_LIBRARY_PATH`
    and `PATH` start with the install's `lib` and `bin`. `CPPFLAGS` starts with `-I<install>/include`. The env passed
    in is not changed.
  - `test_pass_dir_local_not_home`: it is under the clone's `out/` and ends in `runtime/ubsan`.
- [x] **Step 2: Run them and watch them fail.** Run `.venv/bin/python -m pytest -q tests/test_runtime_build.py`.
  Expected: FAIL.
- [x] **Step 3: Implement.**
  - **`build_package`:** a fresh `build/<package>` folder. It runs `<checkout>/<package>/autogen.sh --prefix=<install>`,
    then `make -j<jobs>`, then `make install`, with all output appended to `logs/<package with / as _>.log`. A
    non-zero exit raises `BuildError`.
  - **`canary.cc`:** a constructor function (`__attribute__((constructor))`) doing signed overflow on a `volatile int`,
    so it reports from `canary.cc` as soon as it is loaded.
  - **`build_canary`:** `g++ -shared -fPIC` with the pass flags into `install/lib/`.
- [x] **Step 4: Run them and see them pass.** Run the fast tests and ruff. Expected: PASS, clean.
- [x] **Step 5: Write the `stack` test** `test_canary_reports`. It:
  - builds the canary with the stack env;
  - loads it from a tiny program (`dlopen`) with `UBSAN_OPTIONS=log_path=…`;
  - asserts a report from `canary.cc` that `report.parse_ubsan` reads, with a symbolised frame.

  This is the check for the design's unverified "readable stacks" claim. It is skipped off the cluster.
- [x] **Step 6: Stage.** `git add -- csdebug/runtime/build.py csdebug/runtime/canary.cc tests/test_runtime_build.py tests/test_runtime_build_stack.py`

### Task 4: Run, statuses, output and the command

**Files:**
- Create: `csdebug/runtime/run.py`; modify `csdebug/runtime/__init__.py` (`main = run.main`)
- Modify: `csdebug/cli.py` (`SUBCOMMANDS["runtime"]`)
- Modify: `csdebug/runtime/layout.py` (`module_classes`)
- Test: `tests/test_runtime_run.py`, `tests/test_runtime_layout.py` (`test_module_classes`); `tests/test_cli.py` already lists `"runtime"`

**Interfaces:**
- Consumes: every earlier task's names above; `csdebug.sweep.packages`; `csdebug.clang_tidy.check_checkout`;
  `csdebug.finding.to_json`.
- Produces:
  - `run_env(env: Mapping[str, str], install: Path, run_dir: Path, canary: Path) -> dict[str, str]`;
  - `loaded_libs(stdout: str) -> list[str] | None` (`None` when no `CSDEBUG_LIB` line was printed);
  - `ran_modules(stdout: str) -> dict[str, str] | None`: module name → class, from the macro's
    `CSDEBUG_RAN <module> <class>` lines (only modules with time > 0 are printed); `None` when no such line;
  - `layout.module_classes(checkout: Path, packages: list[str]) -> dict[str, str]` (new, in `layout.py`): class name
    → package, for each `class <Name> ... : public SubsysReco` in a package's headers (`final` and other bases
    allowed; templates ignored);
  - `statuses(packages: list[str], libs: list[str] | None, ran: dict[str, str] | None, install: Path, libraries: dict[str, list[str]], classes: dict[str, str], header_hits: dict[str, str]) -> dict[str, str]`,
    whose values are `"checked"`, `"checked (ran: unknown)"`, `"loaded but never ran"`, `"headers only, via <pkg>"`,
    `"release copy loaded"` or `"unknown"`. A package ran when some class in `ran.values()` maps to it in `classes`.
    `header_hits` maps an unchecked package to the checked package it was reached through (below);
  - `header_hits(rows: list[Row], checked: list[str], roots: Roots) -> dict[str, str]`: for each row whose `package`
    is not `None` and not in `checked`, the first frame whose `path` belongs (`report.package_of`) to a checked
    package gives `{row.package: that package}`;
  - `summary(rows: list[Row], statuses: dict[str, str], mixed: list[str], canary_ok: bool, crashed: int | None) -> list[str]`
    (replaces `first_summary`; keep its MIXED line, error count, assertion count, canary line and exit-code line
    wording);
  - `main(argv: list[str]) -> int`.

- [ ] **Step 1: Write the failing tests.**
  - `test_run_env`: the install's `lib` comes first in `LD_LIBRARY_PATH`, and its `include` first in
    `ROOT_INCLUDE_PATH`. `UBSAN_OPTIONS` contains `print_stacktrace=1`, `halt_on_error=0` and
    `log_path=<run_dir>/ubsan`. `CSDEBUG_CANARY` is the canary path.
  - `test_ran_modules`: `CSDEBUG_RAN PHSimpleVertexFinder PHSimpleVertexFinder` and
    `CSDEBUG_RAN KFP_pipi KFParticle_sPHENIX` give both; no lines gives `None`.
  - `test_module_classes` (temporary tree): `class PHSimpleVertexFinder : public SubsysReco` in a trackreco header
    maps to `offline/packages/trackreco`; a class not deriving from `SubsysReco` is absent.
  - `test_status_checked_and_release_copy`: `libtrackreco.so` loaded from the install, with a trackreco class in
    `ran`, gives `checked`. Loaded from `$OFFLINE_MAIN/lib`, it gives `release copy loaded`.
  - `test_status_never_ran`: loaded from the install, but no module of the package in `ran`, gives
    `loaded but never ran`. When `ran is None`, it is `checked (ran: unknown)`, never plain `checked`.
  - `test_status_unknown_when_macro_exited_early`: when `libs is None`, every listed package is `unknown`
    (Review Focus 3).
  - `test_status_headers_only`: an unchecked package with a report through a checked one gives
    `headers only, via offline/packages/trackreco`.
  - `test_summary_crash_and_mixed`: with `crashed=11` and a non-empty MIXED list, the summary has
    `crash (signal 11): possibly a header mismatch`. It opens with `MIXED: 2 headers differ from ana.590`.
    Without MIXED it says `crash (signal 11)` alone (Review Focus 5).
  - `test_summary_canary_missing`: `canary_ok=False` gives a line saying the checks were not active.
  - `test_off_cluster_exit_2`: `main(["--chain", "kfp"])` with `setup_problems` returning two lines (monkeypatched)
    returns 2 and prints both lines, with no traceback.
- [ ] **Step 2: Run them and watch them fail.** Run `.venv/bin/python -m pytest -q tests/test_runtime_run.py tests/test_runtime_layout.py`.
  Expected: FAIL.
- [ ] **Step 3: Implement `run.py` and wire the CLI.**
  - **Arguments:** keep 4a's (`--chain` required, `--package` adds packages, `--jobs`, `--timeout`, then `--` and
    the macro's arguments). Keep 4a's order of steps 1–7 (including `build.reset_install` before the canary) and its
    config-error handling (F5).
  - **Order:**
    1. `setup_problems`, which exits 2 on any problem;
    2. `check_checkout`;
    3. `stack.stack_env`;
    4. `load_chain`;
    5. `differing_headers` (packages that include a MIXED header are suspect);
    6. `build_canary`, then `build_package` for each package in order (a `BuildError` exits 2);
    7. `root.exe -b -q '<macro>(<args>)'` in `out/<checkout>-<hash>/runtime/runs/<UTC time>/`, with `run_env` and the timeout;
    8. parse every `ubsan.*` file there (`ubsan.assert` included);
    9. `group`, then `statuses`;
    10. write `<run_dir>/findings.json`: `finding.to_json([row.finding for row in rows])`, plus a top-level `"run"`
        object `{"statuses": {...}, "mixed": [...], "canary": bool, "returncode": int, "seconds": float,
        "rows": [{"count": int, "modules": [...], "suspect": bool}, ...]}`, where `rows[i]` belongs to the i-th
        finding;
    11. print the summary.
  - **Exit:** 0, or 1 when the canary report is missing or any package is `release copy loaded`. Results are
    written either way.
  - **Log cap:** the summary notes when the logs passed 1 GiB, and parsing stops there.
- [ ] **Step 4: Run them and see them pass.** Run the same tests, the fast suite and ruff. Expected: PASS, clean.
- [ ] **Step 5: Stage.** `git add -- csdebug/runtime tests/test_runtime_run.py tests/test_runtime_layout.py`

### Task 5: Runtime cases

**Files:**
- Create: `csdebug/runtime/cases.py`, `csdebug/cases/runtime/<case>.cc` (drivers), `csdebug/cases/runtime/expected.toml`
- Modify: `pyproject.toml` package-data (`cases/runtime/*.cc`, `cases/runtime/*.toml`)
- Test: `tests/test_runtime_cases.py` (fast: judging), `tests/test_runtime_cases_stack.py` (`stack`)

**Interfaces:**
- Consumes: `report.parse_ubsan`, `build.CXXFLAGS`/`LDFLAGS`, `stack.stack_env`, the existing case files.
- Produces:
  - `judge(expected: dict, reports_by_case: dict[str, list[Report] | str]) -> list[tuple[str, bool, str]]`
    (case, ok, line to print); a `str` value is why its driver could not run; a case not in the dict has no driver;
  - `run_cases() -> int`, reached by `csdebug runtime --cases`.

- [ ] **Step 1: Write the failing fast tests.**
  - `test_flagged_case_ok`: an expectation `flagged = "null"` plus a report whose message contains `null pointer`
    is ok.
  - `test_blind_case_with_report_fails`: a blind case that reports fails, so a blind spot that starts being caught
    shows up.
  - `test_every_case_has_an_entry`: every `csdebug/cases/*.cc` has an entry in `runtime/expected.toml`.
  - `test_blind_needs_reason`: a blind entry without a reason raises `ValueError`.
  - `test_flagged_case_without_reports_fails`, `test_driver_that_could_not_run_fails` (the reason is in the line) and
    `test_blind_case_without_driver_says_not_run`.
  - `test_drivers_match_expectations`: every flagged case and `overflow_after_guard` has a driver, and every driver an
    entry.
- [ ] **Step 2: Run them and watch them fail.** Expected: FAIL.
- [ ] **Step 3: Implement.**
  - **`expected.toml`:**
    - `null_after_check_logged`, `null_after_check_cout` and `null_return_unchecked`: `flagged = "null"`;
    - `overflow_after_guard`: `flagged = false`, with a driver. Not "bounds": checked 2026-12-17 with the stack's GCC
      14.2, `-fsanitize=bounds` emits no check for an array that is its class's last member (it may be a flexible
      array), and `m_x` is. The real `EventEvaluator.cc` writes into `new float[_maxNHits]`, whose size UBSan can't see
      either. Reason: "UBSan's bounds skips an array that is the class's last member, and can't size the real code's
      new float[]: ASan later";
    - `streak_neighbor_wrap`: `flagged = "assert"` (the recoverable assertions). First change the case to
      `std::array`, as in the real `StreakSidebandFilter`, and recheck the static sweep's expectation for it in
      `csdebug/cases/expected.toml` (run `csdebug cases`);
    - every other case: `flagged = false` with the reason from the design (ASan later, logic bug, uninitialised
      read).
  - **Drivers:** for the flagged cases and `overflow_after_guard` (its blindness is a claim about the checks, so it is
    run). Each `#include "../<case>.cc"` and has a `main` that calls its function with the input that hits the bug;
    `null_after_check_logged`'s also defines `logMissing`. A blind case without a driver is not run, and its line says so.
  - **A crash is expected:** a recoverable null report is followed by the real null read, so those drivers die of
    SIGSEGV after reporting. Judge on the logged reports, never on the exit code. A driver that doesn't compile or
    times out fails its case, with the reason on its line.
  - **The run:** each driver is built with the stack's g++ and the pass flags, then run with `UBSAN_OPTIONS`.
  - **Matching:** a message substring per kind (`null` → `null pointer`, `bounds` → `out of bounds`, `assert` →
    `libstdc++ assertion`). The drivers are built with `build.CXXFLAGS`, `build.assert_flags()` and linked with the
    assertion handler, and run with `CSDEBUG_ASSERT_LOG` as well as `UBSAN_OPTIONS`.
  - **Where:** `build.pass_dir(settings.ROOT).parent / "cases"` (removed and made fresh each time, under
    `run.checkout_lock`), one folder per case for its program and logs. The handler is built there first
    (`build.build_assert_handler`). Compile flags come from `build.build_env`, as in
    `tests/test_runtime_build_stack.py::test_assertions_report_and_go_on`.
  - **The command:** `--cases` and `--chain` exclude each other and one is required. `--cases` runs from any folder (no
    coresoftware checkout), but does the setup check first, like a chain run. Exit 0: all as expected; 1: some not; 2:
    it could not run.
  - **Output:** `ok`/`FAIL` lines and `runtime cases: N ok, M failed`, like `csdebug cases`.
- [ ] **Step 4: Run them and see them pass.** Run the fast tests and ruff. Expected: PASS, clean.
- [ ] **Step 5: Write the `stack` test** `test_runtime_cases_as_expected`. It runs `csdebug runtime --cases` and
  expects exit 0 with `0 failed`.
- [ ] **Step 6: Stage.** `git add -- csdebug/runtime/cases.py csdebug/cases/runtime pyproject.toml tests/test_runtime_cases.py tests/test_runtime_cases_stack.py`

### Task 7: CodeRabbit round 4 and Task 4's leftovers, Python and the handler

**Done 2026-12-17** (staged; Sonnet implemented, Opus reviewed). The handler was run for real in WSL; its new stack
test has not run on a node yet.

**Files:**
- Modify: `csdebug/runtime/run.py`, `csdebug/runtime/report.py`, `csdebug/runtime/build.py`,
  `csdebug/runtime/assert_handler.cc`, `csdebug/audit.py`
- Test: `tests/test_runtime_run.py`, `tests/test_runtime_report.py`, `tests/test_runtime_build.py`,
  `tests/test_runtime_build_stack.py`, `tests/test_audit.py`

Each item is its own failing test first, then the smallest fix. No other behaviour changes.

- [x] **I1** `run.statuses`: with libraries `liba`, `libb` where only the release's `libb` loaded, the status is
  "not loaded", which hides the release copy and exits 0. Any library loaded from the release (or from both) gives
  `release copy loaded`, whatever the order; then any not loaded gives `not loaded`; then the rest. Test both orders.
- [x] **I2** `run.main`'s exit code: only `release copy loaded` counts as bad. `unknown (...)` and `not loaded` must give
  1 too (nothing was proven), as the module docstring says. Put the decision in
  `exit_code(package_statuses: dict[str, str], canary_ok: bool, returncode: int) -> int` and test it. Good statuses:
  `checked`, `checked (ran: unknown)`, `loaded but never ran`, and `headers only, ...`.
- [x] **I3** `run.main`: when `findings.json` can't be written, it returns 2 ("could not run") after a run that did run.
  Print the error and return 1. Update the docstring's exit codes.
- [x] **I4** `run.ran_modules`: a short `CSDEBUG_RAN` line (cut off by a crash) raises `ValueError`. Skip a line without
  three fields. A class name may contain spaces (a template), so keep `split(None, 2)`.
- [x] **I5** *headers only, via X* can never appear: `header_hits` looks for rows in unchecked packages, but `report.group`
  deliberately places a report in an unchecked header at its caller in a checked package. **Keep that placement**
  (`test_report_in_an_unchecked_header_placed_at_its_package_caller` and the audit entries depend on it). Instead:
  - `header_hits(rows, checked, everywhere: report.Roots)`, where `everywhere` lists every package of the checkout and
    `layout.header_owners` of all of them: for each row placed in a checked package, the owner of the report's own
    location (`row.finding.evidence[0][0].path`), when that owner is a package not in `checked`, maps to `row.package`
    (the first one wins);
  - `statuses` adds one `headers only, via <pkg>` entry for each package in `reached`, after the rebuilt ones, sorted;
    its loop over the rebuilt packages no longer looks at `reached`;
  - `main` computes `all_packages(checkout)` once and uses it for `differing_headers` and `everywhere`.
- [x] **I6** `run.main`: the rows' `suspect` is computed twice (`report.group`'s argument, then a rebuild of every row).
  Keep `report.group`'s argument only.
- [x] **I7** `report.INCLUDED`: a header installed straight into `include/` (`include_HEADERS = Top.h`, owner key `Top.h`)
  is not recognised. Accept `/include/Top.h` as well as `/include/<dir>/<name>.h` (a path with more parts after
  `include/` still must not match, and the last `include/` wins when there are two), and make `_relative` work without
  a slash in the name. Tests: `package_of` and the row's file (`<package>/Top.h`) for a flat header; an Eigen path
  stays outside.
- [x] **I8** `build.check_instrumented` refuses a library that needs no check (`int answer() { return 42; }` built with
  the flags has no `__ubsan_handle_*`). Keep the handler as the first proof. Without one, accept the library only when
  GCC's own record of its flags in the debug info carries `-fsanitize=undefined`: `readelf --debug-dump=info
  --dwarf-depth=1 <lib>` prints `DW_AT_producer ... -fsanitize=undefined` per source file (checked with the stack's
  GCC 14.2). Every `DW_AT_producer` line that names `GNU C++` must have it, and there must be at least one; otherwise the
  same `BuildError` as today. Put the text check in `built_with_ubsan(readelf_output: str) -> bool` and test it on
  hand-written text: all with the flag, one without, none at all.
- [x] **I9** `assert_handler.cc`: a report that can't be opened or fully written is lost, and its site stays in `seen`.
  - Build the whole report in a `std::string` first.
  - Write it with `open(O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644)`, `write` (loop on short writes and `EINTR`),
    `fsync` (a quota error can show only there; `EINVAL`/`EROFS`-like "not supported" is not a failure) and `close`.
  - If any step fails, `ftruncate` the file back to its size before the write (best effort), so no half report stays,
    and write the whole report to stderr instead.
  - Use a `pthread_mutex_t` in place of `std::mutex` (with the stack's GCC, `<mutex>` doesn't compile against a newer
    glibc, and this makes the handler testable in WSL).
  - With no `CSDEBUG_ASSERT_LOG`, stderr as today. Update the file's header comment.
- [x] **I10** `run.main` reads only `ubsan.*`, so the fallback reports, which land in `root.log` (stderr goes there),
  never reach the summary. Also take the reports in `root.log` whose message starts with `report.ASSERTION`, through
  `fallback_reports(stdout: str) -> list[report.Report]`. The handler writes each report to exactly one place (I9), so
  nothing counts twice. Other `runtime error:` lines in `root.log` are ignored. Test with a root.log text holding one
  assertion report among ordinary lines and one plain UBSan line.
- [x] **I11** `audit.match`: audit files now hold `source = "runtime"` verdicts, and the sweep's and the write-up's
  matching shows them as orphans ("verdicts match no hit", so the package is never done). `match(entries, hits,
  source="static")` looks only at entries of that source. Test: a runtime entry beside a judged static one gives no
  orphan; a static entry with no hit still does.
- [x] **Stack test** (runs on a node only): beside `test_assertions_report_and_go_on`, the same program with
  `CSDEBUG_ASSERT_LOG` in a folder that doesn't exist reports on stderr and still reaches the end.
- [x] **Check the handler for real in WSL** (it can link there with the recipe in the dispatch): the program from
  `test_assertions_report_and_go_on`, with a good log path (one report in the file, none on stderr) and a missing
  folder (one on stderr). Report the output.
- [x] **Stage** the files above.

### Task 8: CodeRabbit round 4, macros and docs

**Files:**
- Modify: `chains/kfp/Fun4All_HF.C`, `chains/kfp/HF_selections.C`, `chains/jets/Fun4All_CaloJetProductionYear3.C`,
  `chains/README.md`, `docs/design/2026-12-14-runtime-analyzer-design.md`, `requirements-dev.txt` (comment only)

Nothing here can compile a macro: check by reading, and say so. Mark each macro change with a `// csdebug:` comment, as
the earlier fixes do, and change nothing else. Every refusal prints one `CSDEBUG_ERROR` line and calls
`gSystem->Exit(1)`.

- [ ] **I12** `Fun4All_HF.C`, the input list: only the first file's run and DST type are read, so a list that mixes a
  `DST_TRKR_TRACKS` and a `DST_TRKR_SEED` file, or two runs, is run with the first one's setup. Before any input
  manager is made, check every entry's file name against the first one's: the same run
  (`Fun4AllUtils::GetRunSegment(file).first`) and the same kind of DST. The kind comes from a new helper
  `csdebugDstKind(path)`, returning "raw" (`DST_STREAMING_EVENT`, `DST_COMBINED`), "seed", "tracks" or "other" by the
  same substrings and order as `CheckDstType`, which then uses it. On a mismatch, name the offending file. The
  streaming list (63 streams, one run) must still pass.
- [ ] **I13** `Fun4All_HF.C`, calo reconstruction: `std::string emc_prof = getenv("CALIBRATIONROOT")` is undefined when the
  variable is not set. Check for null or empty first, inside the `get_calo_info` block only.
- [ ] **I14** `Fun4All_HF.C`, the kappa map: the CSV is applied to any run, though it covers runs 79509–79516. Add
  `csdebugKappaFirstRun = 79509` and `csdebugKappaLastRun = 79516` to the values block, beside the CSV ("the runs the
  CSV covers: change them with it"). When `doRescale` is true and the input's run is outside, refuse, naming the run
  and the range, and saying to set another CSV or `doRescale = false`.
- [ ] **I15** `Fun4All_HF.C`, the end: after an aborted run (`csdebugRunStatus == Fun4AllReturnCodes::ABORTRUN`) the nine
  `end_kfparticle` calls still publish incomplete ntuples. Skip them all then, and print one line saying that the
  outputs stay in their processing folders because the run was aborted. `End()`, the timers and the csdebug block stay
  as they are.
- [ ] **I16** `HF_selections.C`: the two `kfparticle->getTriggerInfo(true)` calls (pipi, Lambdapi) take
  `get_trigger_info`, so turning the producer off also turns off what reads it. Keep their `//differs` comments.
- [ ] **I17** `Fun4All_CaloJetProductionYear3.C`, the first input's name: `DST-abc-def.root` and `--.root` pass the check.
  Require the name to end in `-<digits>-<digits>.<ext>`: both number fields non-empty and all digits, one extension
  without a dot. `DST_CALO-00079513-00000.root` must pass.
- [ ] **I18** Docs:
  - `chains/README.md`, jets, "When the bug fires": it needs no beam background. The read happens for any good-status
    tower at phi bin 0 with at least `minStreakTwrEne` (0.6 GeV), before the filter decides anything (as in the design,
    success item 3). A quiet input can still have none.
  - `chains/README.md`, kfp: the values block now holds the runs the kappa CSV covers (I14); a list holds one run and
    one kind of DST (I12); keep `outDir` at its default (the run's own folder) or give each run its own, since two
    runs sharing one overwrite each other.
  - The design, section 6 "Duplicates" and wherever else it says the log size is capped: only the *reading* stops at 1
    GiB; what a run writes to disk is not limited. Keep its anti-goal (one noisy line filling the disk) and say it is
    met only by UBSan and the handler reporting each place once.
  - The design, section 8 item 1: `overflow_after_guard` is blind until ASan (the reason in Task 5), and
    `streak_neighbor_wrap` is seen by the recoverable assertions.
  - `requirements-dev.txt`'s header comment: Linux x86_64 with glibc 2.28 or later (the Node wheel).
- [ ] **Stage** the files above.

### Task 6: Cluster quick start

**Files:**
- Modify: `README.md` (new section "Runtime analyzer (cluster)"), `docs/design/2026-12-14-runtime-analyzer-design.md`
  (status line: built, success item 3 still waiting for Brent's list)

- [ ] **Step 1: Write the README section,** in this order:
  1. On an sPHENIX node: source the stack setup for the release, then do the two setup commands.
  2. `cd` to the coresoftware checkout.
  3. `csdebug runtime --cases` (proves the checks on this node, in seconds).
  4. Edit the values block in `chains/kfp/Fun4All_HF.C`.
  5. `csdebug runtime --chain kfp -- <args>`.
  6. Where the results go, what each status means, and what exit 1 means.
- [ ] **Step 2: Verify.** Run the fast suite, ruff and the scrub over all tracked and staged files. Expected: all
  pass, with timings reported.
- [ ] **Step 3: Stage.** `git add -- README.md docs/design/2026-12-14-runtime-analyzer-design.md`

### Task 9: CodeRabbit round 5

Six findings on the pushed branch (45c998f), each checked against the code. Brent approved the fixes 2026-12-17.

**Files:** `csdebug/runtime/{setup,run}.py`, `tests/test_runtime_{setup,run}.py`, `chains/kfp/Fun4All_HF.C`,
`chains/jets/Fun4All_CaloJetProductionYear3.C`, `README.md`, `chains/README.md`.

- [x] **R1, both macros: tell an aborted run from used-up input.** Fun4All sums the inputs' return codes, so two inputs
  ending in the same pass give -2, the value of `ABORTRUN`: a complete run exits 1. And a module's `ABORTPROCESSING` (-4)
  counts as a complete run. An input that ends closes itself, and a module runs only after every input was read. So,
  directly after `se->run(nEvents)` and before `se->End()`:
  `csdebugAborted` = the status is not 0 and every manager in `se->getSyncManager()->GetInputManagers()` has
  `IsOpen()` true. Use it in place of every `csdebugRunStatus == Fun4AllReturnCodes::ABORTRUN` test (kfp: publication and
  exit; jets: exit). Include `<fun4all/Fun4AllSyncManager.h>`. Correct the old comment on the status, and drop the
  `Fun4AllReturnCodes.h` include only if nothing else in that macro uses it. Don't use `retcodestats`: the server
  returns `ABORTRUN` for an unknown module return code without counting it.
- [x] **R2, jets macro:** the name check must accept only names `Fun4AllUtils::GetRunSegment` reads the same way: the
  extension is exactly `.root`, and the run and segment fields have 1 to 9 digits. Update its comment, its error text
  and the matching sentence in `chains/README.md`.
- [x] **R3, `setup.py`:** `setup_problems` gains one line when the clone's path (`settings.ROOT`) holds whitespace: the compiler
  flags and autotools split paths at spaces, so clone somewhere else; name the path. It must reach `--cases` and `--chain`
  alike. Take the path as a keyword parameter defaulting to `settings.ROOT`, as `os_release` does. Test: a path with a
  space gives the line, one without gives none. The checkout's path isn't used in flags the same way: for `--chain`, look
  at whether it is (`build_package`), and report what you find instead of extending the check.
- [x] **R4, `run.py`:** `header_hits` reads merged rows, and `report.group` keeps only the first report's evidence, so of two
  unchecked headers with the same message and caller file only one gets `headers only`, depending on order. Make it read
  every report before grouping, placing each with the same rule `group` uses (make `report._place` public as `place`
  rather than copy it). Findings, rows and counts stay as they are; the first checked package still wins per owner. Tests: both
  orders of two such reports give both owners; adapt the existing `header_hits` test and keep what it checks.
- [x] **R5, `README.md`** step 4: the macro's path as seen from the coresoftware checkout (`../coresoftware-debug-tools/...`).
- [x] **R6, kfp macro:** `csdebugDstKind` returns `"streaming"` for `DST_STREAMING_EVENT` and `"combined"` for `DST_COMBINED`
  instead of `"raw"` for both, so a list mixing them is refused; `CheckDstType` treats both as `"raw"` was. Decide
  `groupIntoOneManager` from `firstKind` (not a second name search). Behaviour for an unmixed list must not change.
  Update the comments that name the kinds.
- [x] **Verify:** fast suite, ruff, scrub and basedpyright, with timings. The macros can't be compiled off the cluster: check
  them by reading, and say so.
- [x] **Stage** the files above by path.

Declined: partial publication of the KFP outputs when one rename fails (the run already exits 1, and the outputs aren't used).

## After the last task (on the cluster, by Brent)

The plan cannot run these from this machine:
- `pytest -m stack` on a node: the canary and the runtime cases;
- `csdebug runtime --chain kfp -- <args>` on a short streaming input.

Expected: the canary reports with function names; every listed package is `checked`; the runtime cases end
`0 failed`. Anything else goes back through a fix task. Success item 3 (Brent's real-bug list) gets written into the
design before this first chain run.
