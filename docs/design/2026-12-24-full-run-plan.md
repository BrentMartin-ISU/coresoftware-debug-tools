# Full Run Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `csdebug full run` builds all of coresoftware with the runtime checks once, keeps it up to date, runs unedited
macros from `sPHENIX-Collaboration/macros` in a few condor jobs, several macros in each, and merges everything into one report.

**Architecture:** a new package, `csdebug/full/`, on top of `csdebug/runtime/`. A build job updates one cache and hard-links a
snapshot; each macro job runs a group of macros from the snapshot, one after another, with a small Fun4All module (the watcher)
recording what happened; the submitting node merges. DAGMan orders them.

**Tech Stack:** Python 3.12+ standard library, pytest, GCC 14 and ROOT 6.32 from the stack, HTCondor 25 with DAGMan, `isql`.

**Spec:** `docs/design/2026-12-24-full-run-design.md`

## Rules for the implementer

- One task at a time, from its text here. Task state lives in this file's checkboxes and in
  `.superpowers/sdd/2026-12-24-full-run-plan/progress.md`.
- **Never commit.** End a task with `git add -- <its files>`; Brent reviews the staged diff and commits.
- Test first: write the tests, see them fail, implement, see them pass.
- Before staging, in WSL from the repository root, all of: `timeout 300 .venv/bin/python -m pytest -q -m "not stack"`,
  `.venv/bin/pre-commit run --all-files` (after `git add`; run again if ruff format rewrote a file). Report the timings.
- Nothing here can be proven off the cluster except what a fast test covers. Say so; don't claim a build or a job works.
- **Cluster steps** are done by the reviewing session, not the implementer. It tells Brent first what runs, and whether on
  the node or on condor.

## Global Constraints

- Standard library only; no new dependencies; no shell or Perl scripts of ours.
- Nothing from a real run is committed: no output, counts, file lists or logs. Test text is written by hand. No host names.
  Run numbers and production paths are allowed.
- Everything the full run writes is under `F = settings.ROOT/"out"/<checkout>-<hash>/"full"`, where `<checkout>-<hash>` is
  `compile_commands.out_dir(checkout).name`:

  | Path | Holds |
  |---|---|
  | `F/cache/source/`, `F/cache/source.files` | the copy that is compiled, and the list of files synced into it |
  | `F/cache/install/` | the `current` install: the one prefix ever configured |
  | `F/cache/state.json`, `F/cache/lock` | what is built; who is building |
  | `F/snapshots/<run>/install/`, `F/snapshots/<run>/build.json` | hard links to the install; what it holds |
  | `F/runs/<run>/` | `source/` (frozen copy), `run.json`, `jobs/<name>.json`, `results/<name>/`, `report.md`, `findings.json` |
  | `F/inputs.json`, `F/history.json`, `F/last-full` | file lists found; which macro ran which package, and how long it took; the last full run's id |
  | `settings.ROOT/"out"/"macros"/<commit>/` | the macros repository at the pinned commit, never changed |

- `<run>` is the UTC time, `%Y%m%dT%H%M%SZ`.
- Defaults: 100 events for data, 5 for simulation; 2 hours; 8192 MiB; logs capped at 64 MiB each, start and end kept. Build job:
  4 cores, 12 GB, 6 hours, two packages at a time, `make -j2`.
- **Few condor jobs, never many short ones.** Macros are grouped to about 3600 s of expected time a job (900 s for one that never
  ran), at most 8 hours a job and 10 jobs at once. No condor job for the report, nor for a build with nothing to do. Every
  submission needs Brent's yes when it is more than one small job.
- The site rejects a submission whose `log` isn't under `/tmp/`.
- Check flags stay those of `csdebug/runtime/build.py`.
- Status words, exactly:
  - macro: `ran`, `cut short`, `stopped early`, `failed`, `no events`, `not checked`, `no input`, `skipped`, `not set up`, `lost`;
  - package: `ran`, `loaded, a library`, `loaded, no module seen running`, `release copy`, `not loaded`, `did not build`.
- The word "clean" never appears in a report.
- JSON files are written to `<name>.part`, then renamed.

## Review Focus

1. **A job condor removes or loses leaves macros without a result.** The retry runs only those (Task 8); the report lists any still
   without one as `lost`, never leaves them out (Task 9).
2. **A macro prints a cut-off last line or dies mid-write.** The watcher's file is replaced whole each time, and a bad last line
   is skipped (Task 1).
3. **A package that fails after its headers were installed** must not leave them: its users would mix our headers with the
   release's library (Task 5).
4. **A string argument with a quote or backslash, or a default with commas inside braces or quotes,** must not shift the other
   arguments (Task 6).
5. **A second `full run` while the first is still building** must wait and must not change the first one's source or
   libraries (Tasks 4 and 5).

## File map

| File | Responsibility |
|---|---|
| `csdebug/runtime/watcher.cc`, `start.C` | the module that records a run; the script that loads it before the macro |
| `csdebug/runtime/build.py` (changed) | per-package exceptions, staged installs, the watcher's build |
| `csdebug/runtime/layout.py` (changed) | `reached_headers`, taken out of `differing_headers` |
| `csdebug/full/watch.py` | reads the watcher's file |
| `csdebug/full/job.py` | runs one macro under limits; its status, coverage and findings |
| `csdebug/full/source.py` | frozen copy, sync, fingerprints |
| `csdebug/full/cache.py` | order, what is out of date, the build job, lock, snapshot |
| `csdebug/full/table.py` | `chains/full/macros.toml`, a macro's parameters, the call, the write check |
| `csdebug/full/inputs.py` | file lists from the catalog and the raw folders; can they be read |
| `csdebug/full/submit.py` | what to run, the run folder, the DAG |
| `csdebug/full/report.py` | merge, statuses, verdicts, `report.md` |
| `csdebug/full/__init__.py` | `main(argv)`: `run`, `report`, and `build`, `job` for condor |

---

### Task 1: The watcher

**Files:**
- Create: `csdebug/runtime/watcher.cc`, `csdebug/runtime/start.C`, `csdebug/full/__init__.py` (empty for now), `csdebug/full/watch.py`
- Modify: `csdebug/runtime/build.py`, `pyproject.toml` (`packages` gains `csdebug.full`; package data gains `*.C`)
- Test: `tests/test_full_watch.py`, `tests/test_runtime_build_stack.py`

**Interfaces:**
- Produces: `build.WATCHER_LIB = "libcsdebug_watcher.so"`; `build.build_watcher(folder: Path, env: Mapping[str, str]) -> Path`;
  `watch.Watched(events: int, modules: dict[str, str], ran: dict[str, str], libs: list[str], ended: bool)` (frozen
  dataclass, name to C++ class); `watch.read_watch(text: str) -> Watched`. Environment: `CSDEBUG_CANARY`,
  `CSDEBUG_WATCHER` (library paths), `CSDEBUG_WATCH_FILE`.

- [x] **Step 1: Write the failing tests**

```python
TEXT = """CSDEBUG_EVENTS 3
CSDEBUG_MODULE MBDRECO MbdReco
CSDEBUG_MODULE HIST Fill<int, 3>
CSDEBUG_RAN MBDRECO MbdReco
CSDEBUG_LIB /a/lib/libmbd.so
CSDEBUG_END
"""

def test_read_watch():
    got = watch.read_watch(TEXT)
    assert got == watch.Watched(3, {"MBDRECO": "MbdReco", "HIST": "Fill<int, 3>"}, {"MBDRECO": "MbdReco"}, ["/a/lib/libmbd.so"], True)

def test_read_watch_cut_off_and_empty():
    assert watch.read_watch("CSDEBUG_EVENTS 2\nCSDEBUG_RAN MBD") == watch.Watched(2, {}, {}, [], False)
    assert watch.read_watch("") == watch.Watched(0, {}, {}, [], False)
```

  Marked `stack`, beside the canary's test: `test_watcher_builds` builds it into `tmp_path` and asserts `nm -D` names
  `csdebug_watch`.

- [x] **Step 2: Run them; expect** `ModuleNotFoundError: csdebug.full`.
- [x] **Step 3: Implement `watch.py`** as above. `run.ran_modules` and `run.loaded_libs` show the line format; both stay.
- [x] **Step 4: Write `watcher.cc`.** `class CsdebugWatcher : public SubsysReco`, named `CSDEBUG_WATCHER`, and
  `extern "C" void csdebug_watch()`, which registers one with `Fun4AllServer::instance()`.
  - `process_event` adds 1 to its count, writes on events 1 to 10 and then every 10th, and returns `EVENT_OK`. `End` writes with the
    `CSDEBUG_END` line and returns 0. `ResetEvent` does nothing.
  - Writing: to `$CSDEBUG_WATCH_FILE.part`, then `rename`. Module names come from `timer_begin()`/`timer_end()` with the text from
    the last `_TOP` removed, the object from `getSubsysReco`, the class from `abi::__cxa_demangle(typeid(*reco).name())`,
    "ran" from `get_accumulated_time() > 0`, libraries from `/proc/self/maps`. It leaves itself out. The end block of
    `chains/jets/Fun4All_CaloJetProductionYear3.C` is the model.
  - No environment variable: it does nothing. It must never throw or change the event.
- [x] **Step 5: Write `start.C`:** `void start()` loads `$CSDEBUG_CANARY`, then `$CSDEBUG_WATCHER`, finds `csdebug_watch` with
  `gSystem->DynFindSymbol("*", "csdebug_watch")` and calls it. A failed load or lookup prints `CSDEBUG_ERROR <what>` and calls
  `gSystem->Exit(3)`.
- [x] **Step 6: Implement `build_watcher`** like `build_canary`, with `-std=c++20`, `-I<folder>/install/include`,
  `-I$OFFLINE_MAIN/include`, `root-config --cflags`, `-L<folder>/install/lib -L$OFFLINE_MAIN/lib -lfun4all -lSubsysReco -lphool`.
  All three tool builders (`build_canary`, `build_assert_handler`, `build_watcher`) delete the old output file first: it may
  be hard-linked into a snapshot.
- [x] **Step 7: Run the fast tests; expect** PASS, and the stack test skipped. Stage.

### Task 2: One macro, under limits

**Files:**
- Create: `csdebug/full/job.py`
- Modify: `csdebug/full/__init__.py` (`main(argv) -> int` with `job`), `csdebug/cli.py` (`SUBCOMMANDS["full"]`), `tests/test_cli.py`
- Test: `tests/test_full_job.py`

**Interfaces:**
- Consumes: Task 1; from `runtime`: `run.run_env`, `run.where_loaded`, `run.fallback_reports`, `run.CANARY_REPORT`, `run._read_logs`
  (make it public: `read_logs`), `report.parse_ubsan`, `quiet`, `group`, `Roots`, `layout.*`, `finding.to_json`.
- Produces:

```python
@dataclass(frozen=True)
class JobSpec:            # jobs/<name>.json, one key per field
    name: str             # the macro's path with "/" as "__", no ".C"
    macro: str            # absolute path in the macros copy
    macros: str           # that copy's root
    arguments: str        # C++ text between the parentheses
    events: int           # asked for; 0: the macro fixes its own count
    lists: dict[str, list[str]]   # file name in the job's folder -> its lines
    snapshot: str         # holds install/ and build.json
    source: str           # the run's frozen copy, read for packages, headers and classes
    prefix: str           # the path the libraries were compiled from (F/cache/source)
    out: str              # results/<name>/
    seconds: int
    memory_mib: int

@dataclass(frozen=True)
class Ended:
    code: int | None      # None when we stopped it
    stopped: str          # "", "time" or "memory"
    peak_mib: int

def guarded(command, cwd: Path, env, log: Path, seconds: int, memory_mib: int) -> Ended
def macro_status(canary: bool, ended: Ended, watched: Watched, asked: int) -> tuple[str, str]   # status, reason
def coverage(packages: list[str], watched: Watched, install: Path, libraries: dict[str, list[str]], classes: dict[str, str]) -> dict[str, str]
def trimmed_copy(src: Path, dst: Path, cap: int = 64 << 20) -> bool   # True when something was cut
def run_job(spec: JobSpec) -> int
```

  `build.json`: `{"release", "commit", "dirty", "packages": {name: {"state": "built" | "failed", "problem", "own", "sources"}},
  "mixed": {package: [header, ...]}}`.
  `results/<name>/result.json`: `{"name", "status", "reason", "events", "asked", "seconds", "peak_mib", "capped", "cut",
  "packages": {name: status}, "rows": [{"count", "modules", "suspect", "lines"}], "findings": [...]}`, rows and findings in the same order.

- [x] **Step 1: Write the failing tests**

```python
OK = job.Ended(0, "", 900)
SEEN = watch.Watched(100, {}, {}, [], True)

@pytest.mark.parametrize("canary, ended, watched, asked, want", [
    (True, OK, SEEN, 100, "ran"),
    (True, OK, SEEN, 0, "ran"),
    (False, OK, SEEN, 100, "not checked"),
    (True, job.Ended(None, "time", 1), SEEN, 100, "stopped early"),
    (True, job.Ended(None, "memory", 1), SEEN, 100, "stopped early"),
    (True, job.Ended(1, "", 1), SEEN, 100, "failed"),
    (True, job.Ended(-11, "", 1), SEEN, 100, "failed"),
    (True, OK, replace(SEEN, ended=False), 100, "failed"),
    (True, OK, replace(SEEN, events=0), 100, "no events"),
    (True, OK, replace(SEEN, events=40), 100, "cut short"),
])
def test_macro_status(canary, ended, watched, asked, want):
    assert job.macro_status(canary, ended, watched, asked)[0] == want
```

  - `test_coverage`: one package for each of the first five package statuses; a package with an ours and a release library
    is `release copy`; a package with one of its two libraries loaded, ours, counts as loaded.
  - `test_guarded_time`: `sleep 60` with `seconds=1` gives `Ended(None, "time", ...)` in under 10 s, and no child is left alive (use
    `_alive` from `tests/test_runtime_run.py`).
  - `test_guarded_memory`: a Python child holding 300 MiB with `memory_mib=100` gives `"memory"` and `peak_mib >= 100`.
  - `test_trimmed_copy`: 100 bytes with `cap=20` keeps the first 10 and last 10 with a line naming the 80 bytes cut between them,
    and returns True; 20 bytes are copied unchanged, returning False.
  - `test_run_job_writes_a_result`: with `guarded` and `stack.stack_env` replaced, the fake writing a watch file and a `ubsan.1`
    holding a canary report and one hand-written report, `result.json` has status `ran` and one finding placed in its package. The
    command is `["root.exe", "-b", "-q", <start.C>, '<macro>(100, "x")']`.
  - `test_missing_root_is_a_result`: `guarded` raising `OSError` still writes a result: `failed`, with the error as reason.

- [x] **Step 2: Run them; expect** failures on the missing module.
- [x] **Step 3: Implement.** Decisions the tests leave open:
  - Working folder: a new folder under `$_CONDOR_SCRATCH_DIR`, else under `tempfile.gettempdir()`; removed at the end. Only `root.log`,
    `watch.txt` and `ubsan.*` are copied to `out`, trimmed.
  - `guarded` starts a new session, and once a second adds up the resident memory of the processes in it from `/proc/*/stat`. The
    limit is `memory_mib`; condor's request is 512 MiB more (Task 8), so we stop first and can say why.
  - `ROOT_INCLUDE_PATH`: install, the macro's own folder, `<macros>/common`, then the stack's.
  - `Roots.checkout` is `spec.prefix`; packages, headers, libraries and classes are read from `spec.source`. Checked packages are those
    `built` in `build.json`. Suspect packages are the keys of `mixed`.
  - `csdebug full job SPEC.json` exits 0 whenever `result.json` was written.
- [x] **Step 4: Run the fast tests; expect** PASS. Stage.

### Gate: the trial (cluster, on the node)

Uses the build of 2026-12-23 (`out/<checkout>/full-build/install`), a `build.json` written from its `results.json`, two hand-written specs
in `out/`, and the live checkout as both `source` and `prefix`.

- [x] The snapshot is a hard-linked copy in another folder, not the build's own: libraries that remember their install folder would
  otherwise load from there and read `release copy`.
- [x] `Fun4All_G4_sPHENIX.C`, 1 event, then `Fun4All_JetSkimmedProductionYear3.C` on run 75391's DST_CALOFITTING file with 100 and
  with 1000 events. The simulation macro's default input is a web address: note whether a node can read it.
- [x] **Passes when**, for both: the canary reported; `watch.txt` has `CSDEBUG_END` although the macro calls `gSystem->Exit`; its modules
  are those the macro registered (compare with `root.log`); no package reads `release copy` except known failures.
- [x] Record: does `StreakSidebandFilter.cc:83` appear at 100, at 1000; peak memory; time. Numbers stay in `.superpowers/`.
- **If the watcher fails:** stop. `job.py` then writes a copy of the macro into the job's folder with the canary and end blocks put in
  before `se->End()`, and Tasks 1 and 2 are revised first. Tell Brent.
- [x] One small **condor** job (tell Brent): does the clone's Python start with only `LD_LIBRARY_PATH` passed; can it write to `out/`,
  hard-link there, and create a file with `O_CREAT | O_EXCL` that the node sees.

### Task 3: Per-package exceptions and staged installs

**Files:** Modify `csdebug/runtime/build.py`. Test: `tests/test_runtime_build.py`.

**Interfaces:**
- Produces: `build.Exempt(flags: str = "", no_code: bool = False)` (NamedTuple); `build.EXEMPT: dict[str, Exempt]`;
  `build_package(checkout, package, folder, env, jobs, stage: Path | None = None) -> None`;
  `staged(stage: Path, install: Path) -> Path` (where the install's files are inside the stage).

- [x] **Step 1: Write the failing tests**
  - `test_exempt_packages`: `EXEMPT` is exactly `offline/packages/trackbase_historic` and `offline/packages/NodeDump` with
    `-fno-sanitize=vptr`, and `simulation/g4simulation/g4dst` with `no_code=True`.
  - `test_exempt_flags_follow_the_pass_flags`: in the site file of an exempt package, `-fno-sanitize=vptr` comes after
    `-fsanitize=undefined` in both `CXXFLAGS` and `CFLAGS`; another package's site file doesn't have it.
  - `test_two_packages_have_their_own_site_files`: building `a` and `b` leaves `sites/a.site` and `sites/b.site`, and each build's
    `CONFIG_SITE` names its own.
  - `test_stage_installs_with_destdir`: the third step is `["make", "install", f"DESTDIR={stage}"]`, and `check_instrumented` gets
    `staged(stage, install)`.
  - `test_no_code_skips_the_check`: a library without handlers passes for `g4dst` and is refused for another package.
- [x] **Step 2: Run; expect** FAIL. **Step 3: Implement**; `csdebug runtime` gets the same exceptions. **Step 4: Run; expect** PASS. Stage.

### Task 4: Frozen source and fingerprints

**Files:** Create `csdebug/full/source.py`. Modify `csdebug/runtime/layout.py`. Test: `tests/test_full_source.py`, `tests/test_runtime_layout.py`.

**Interfaces:**
- Produces:

```python
class Prints(NamedTuple):
    own: str       # its own files only
    sources: str   # own files, reached headers of other packages, flags, tool files, release

def freeze(checkout: Path, dest: Path) -> dict      # {"commit": str, "dirty": bool, "files": [relative paths]}
def sync(frozen: Path, files: list[str], source: Path) -> None
def find_packages(root: Path) -> list[str]          # a Makefile.am and an autogen.sh, outside hidden folders
def fingerprints(root: Path, files: list[str], packages: list[str], release: str) -> dict[str, Prints]
```
  `layout.reached_headers(checkout: Path, package: str, owned: dict[str, Path]) -> dict[str, Path]`: the headers in `owned` that the
  package's sources reach, directly or through each other. `differing_headers` uses the same walk and keeps its results.

- [x] **Step 1: Write the failing tests** (a small git repository in `tmp_path`: packages `base` with `Base.h`, `user` whose `.cc`
  includes `<base/Base.h>`, `far` including nothing)
  - `test_freeze`: tracked and new untracked files are copied with their modes, ignored ones aren't, an uncommitted edit is in the
    copy, `dirty` is True, a tracked file deleted from disk is left out.
  - `test_sync`: an unchanged file keeps its modification time; a file gone from the frozen copy is deleted from `source`; a
    file `autogen.sh` made there stays.
  - `test_header_edit_reaches_users`: after editing `Base.h`, `own` changes for `base` only; `sources` for `base` and `user`, not `far`.
  - `test_header_reached_through_another`: `base/Base.h` includes `<deep/Deep.h>`; editing `Deep.h` changes `user`'s `sources`.
  - `test_nested_package_is_not_its_parents`: a file under `a/b` (itself a package) changes `a/b`, not `a`.
  - `test_release_flags_and_tool_files_count`: another release, a changed `build.CXXFLAGS`, or a changed `EXEMPT` entry
    changes `sources` but not `own`.
- [x] **Step 2: Run; expect** FAIL. **Step 3: Implement:** SHA-256 over sorted (path, content hash) pairs; file list from
  `git ls-files -co --exclude-standard -z`; `sync` keeps its list in `source.files`. **Step 4: Run; expect** PASS. Stage.

### Task 5: The build cache

**Files:** Create `csdebug/full/cache.py`. Modify `csdebug/full/__init__.py` (`build RUNDIR`). Test: `tests/test_full_cache.py`.

**Interfaces:**
- Consumes: Tasks 3 and 4.
- Produces:

```python
@dataclass(frozen=True)
class Entry:                 # state.json: {"release": str, "packages": {name: Entry}}
    state: str               # "built", "failed" or "unfinished"
    prints: Prints
    links: dict[str, bool]   # each package it links -> True: ours, False: the release's
    files: list[str]         # what it installed, relative to the install
    problem: str
    seconds: float

def buildable(root: Path, packages: list[str]) -> list[str]                  # without SKIPPED; ValueError if two install one library
def needs(root: Path, packages: list[str]) -> dict[str, set[str]]           # -l lines of its Makefile.am
def in_order(graph: dict[str, set[str]]) -> list[str]                        # ValueError naming a loop
def out_of_date(package: str, state: dict[str, Entry], prints: dict[str, Prints], links: dict[str, bool]) -> bool
def planned(order: list[str], graph, state, prints) -> list[str]             # for --dry-run and the choice of macros
def place(staged: Path, install: Path) -> list[str]
def remove(install: Path, files: list[str]) -> None
def shared_lock(path: Path, beat: float = 60, dead: float = 900, wait: float = 6 * 3600) -> ContextManager[Callable[[], None]]   # check()
def snapshot(install: Path, dest: Path) -> None
def build_all(rundir: Path) -> int
```

- [x] **Step 1: Write the failing tests** (`build.build_package` replaced by one that writes a library and headers into the stage)
  - `test_nothing_changed_builds_nothing`; `test_cc_edit_builds_one_package`; `test_header_edit_builds_its_users`.
  - `test_failed_package`: its users build with `links == {failed: False}`; its headers are gone from the install; a second run builds
    neither again; once it builds, its users are rebuilt.
  - `test_unfinished_is_rebuilt`: an entry left `unfinished` is out of date. State is saved as `unfinished` before the package's old
    files are removed.
  - `test_headers_before_builds`: two packages including each other's headers both see the other's **new** header when they build.
  - `test_snapshot_survives_a_rebuild`: after `snapshot`, rebuilding a package leaves the snapshot's bytes unchanged, and an
    unchanged file has the same inode in both.
  - `test_removed_header_leaves_the_install`.
  - `test_lock`: a second holder waits; a lock whose file wasn't touched for `dead` seconds is taken over; two waiters taking over
    at once don't both get it.
  - `test_loop_is_named`; `test_mixed`: `build.json`'s `mixed` lists a built package reaching a failed package's header that differs from
    the release's, and not one reaching an identical header.
- [x] **Step 2: Run; expect** FAIL.
- [x] **Step 3: Implement `build_all`** in this order: lock; `sync` the run's frozen copy into `F/cache/source`; fingerprints and plan; assertion
  handler; for every planned package mark `unfinished`, remove its old files and copy its `layout.installed_headers` into the install;
  then build with two worker threads, a package starting when all it links are finished, longest remaining chain first;
  then canary and watcher; `snapshot`; `build.json`.
  - A package that becomes out of date only because something it links changed sides is picked up when its turn comes, though it
    wasn't planned.
  - A worker thread that fails with anything but `BuildError` stops the job (nonzero exit), leaving `unfinished` entries.
  - Lock file: a finished file hard-linked into place, holding host, process, condor job id and a random token, touched every `beat`
    seconds. It is dead when a waiter sees it unchanged for `dead` seconds of its own clock. Take-over: whoever creates
    `lock.<token>.taken` (`O_EXCL`) checks that the lock is still the dead one, then replaces it. `check()` raises once the lock is lost.
  - Another release than `state.json`'s: remove `install/`, start from an empty state.
- [x] **Step 4: Run; expect** PASS. Stage.
- [x] **Step 5 (cluster, condor; tell Brent):** the first full build, about 1 h 40 min. Check: two packages failing at most (`g4jets` expected);
  a second build job builds nothing; touching one `.cc` builds one package. Record time and peak memory in `.superpowers/`.

### Task 6: The macro table

**Files:** Create `csdebug/full/table.py`, `chains/full/macros.toml` (the pin, the runs, and the jets and simulation macros). Modify
`chains/README.md`. Test: `tests/test_full_table.py`.

**Interfaces:**
- Produces: `Macro(path, args: dict[str, object], input: str | None, events: int | None, hours: float, memory_mib: int, lists: dict[str, str],
  main: bool, reviewed: str, skip: str)`; `Table(commit: str, runs: dict[str, Run], macros: dict[str, Macro])`; `Run(number: int, tags: dict[str, str])`;
  `load_table(path: Path) -> Table`; `parameters(text: str, name: str) -> list[tuple[str, str | None]] | None` (name and default text; None: no
  function of that name); `arguments(macro: Macro, params, files: dict[str, list[str]]) -> tuple[str, dict[str, list[str]]]` (the C++ text, and the
  list files to write); `writes_outside(text: str) -> list[str]`; `problem(macro: Macro, text: str) -> str` ("" when it can run);
  `runnable(root: Path) -> list[str]` (every `.C` outside `common/` that names `Fun4AllServer`).

```toml
commit = "ecc82eed0b922809b516ab396b2e38a2d7ecaf77"

[runs.auau]
number = 75391
tags = { DST_CALOFITTING = "pro001_pcdb001_v001" }

[[macro]]
path = "JetProduction/Fun4All_JetSkimmedProductionYear3.C"
main = true
input = "auau"
args = { nEvents = "{events}", fname = "{file:DST_CALOFITTING}" }
```

  **Arguments go by parameter name.** Parameters the entry doesn't name keep the macro's own default, written out only up to the last
  named one. So an argument added in the middle upstream can't take another's value, and a renamed one is refused.

- [x] **Step 1: Write the failing tests**

```python
TEXT = '''int Fun4All_X(  // comment, with a comma
    const int nEvents = 1,
    const std::string &fname = "a,b(.root",
    std::vector<int> v = {1, 2},
    const std::string &out = "o.root")
{ Fun4AllServer *se; }'''

def test_parameters():
    assert table.parameters(TEXT, "Fun4All_X") == [("nEvents", "1"), ("fname", '"a,b(.root"'), ("v", "{1, 2}"), ("out", '"o.root"')]
    assert table.parameters(TEXT, "Other") is None

def test_arguments_fill_the_gap():
    m = macro(args={"nEvents": "{events}", "out": 'q"\\.root'}, events=100)
    assert table.arguments(m, table.parameters(TEXT, "Fun4All_X"), {})[0] == r'100, "a,b(.root", {1, 2}, "q\"\\.root"'
```

  - `test_file_and_list`: `{file:T}` with one file becomes its quoted path, with two it is refused; `{list:T}` becomes `"T.list"` and that file
    is in the returned lists; an entry's `lists = {"gl1daq.list" = "GL1"}` adds that file.
  - `test_problem`: refuses, naming the cause: an unknown parameter; a parameter with neither value nor default; `events` below 1; no
    `{events}` anywhere unless `events = "macro"` (stored as None, `JobSpec.events` 0); no function named as the file; `system(`,
    `gSystem->Exec`, `popen` or an absolute default output folder without `reviewed`.
  - `test_load_table_refuses`: an unknown key, a macro listed twice, an `input` that isn't in `runs`, a `commit` that isn't 40 hex digits.
  - `test_the_committed_table_loads`.
- [x] **Step 2: Run; expect** FAIL. **Step 3: Implement.** **Step 4: Run; expect** PASS. Stage.

### Task 7: Inputs

**Files:** Create `csdebug/full/inputs.py`. Test: `tests/test_full_inputs.py`.

**Interfaces:**
- Consumes: `table.Run`.
- Produces: `find(run: Run, wanted: str, env, known: dict) -> list[str]`; `unreadable(paths: list[str], seconds: float = 10) -> list[str]`;
  `InputError(ValueError)`.

- [x] **Step 1: Write the failing tests**
  - `test_query`: for `DST_STREAMING_EVENT` the SQL passed to `isql FileCatalog_read -b -d'|'` on standard input has the run number,
    `segment=0`, the tag, and a type match covering the name itself and `name_...`; the output lines become sorted paths.
  - `test_names_are_checked`: a type or tag that isn't `[A-Za-z0-9_]+` is refused before any query.
  - `test_errors`: no rows, a nonzero exit or a 60 s timeout raises `InputError` naming run and type.
  - `test_raw`: `raw:GL1` globs `/sphenix/lustre01/sphnxpro/physics/GL1/physics/*-000<run>-0000.*` (root replaced in the test).
  - `test_known_is_used`: a list already in `known` makes no query.
  - `test_unreadable`: a missing file, an empty file, and one whose check runs past the limit are returned; a good one isn't.
- [x] **Step 2: Run; expect** FAIL. **Step 3: Implement:** each file is read (1 byte) by a child process with a time limit, 8 at once, since a hung
  file system can't be interrupted inside Python. **Step 4: Run; expect** PASS. Stage.

### Task 8: Choose, prepare, submit

**Files:** Create `csdebug/full/submit.py`. Modify `csdebug/full/__init__.py` (`run`; `job` takes several specs), `csdebug/full/job.py`
(`run_jobs`). Test: `tests/test_full_submit.py`, `tests/test_full_job.py`.

**Interfaces:**
- Consumes: Tasks 2 and 4 to 7.
- Produces:

```python
class Choice(NamedTuple):
    macros: list[str]        # to run
    not_run: list[str]       # use a rebuilt package, but were left out
    unreached: list[str]     # rebuilt packages with modules that no macro ran

def cover(packages: set[str], ran: dict[str, set[str]]) -> list[str]         # greedy; ties by name
def choose(changed: set[str], rebuilt: set[str], modules: set[str], history: dict[str, dict[str, list[str]]], main: set[str]) -> Choice
def groups(specs: list[JobSpec], took: dict[str, float], target: float = 3600, unknown: float = 900) -> list[list[JobSpec]]
def dag(jobs: list[str], build: bool, report: str, rundir: Path, tmp: Path) -> str      # job names; whether there is a build job; the report's command
def submit_files(rundir: Path, python: str, env: Mapping[str, str], jobs: dict[str, list[JobSpec]], build: bool, tmp: Path) -> dict[str, str]    # file name -> text

# job.py
def run_jobs(paths: list[Path], budget: float = 8 * 3600) -> int     # 0 when every spec has a result.json
```
  Jobs are named `macros-01`, `macros-02`, ... and run `csdebug full job SPEC.json...`.
  `history.json`: `{macro: {"ran": [packages], "loaded": [packages], "seconds": last time taken}}`. `run.json`: `{"id", "whole", "commit", "dirty", "release", "macros_commit",
  "submitted": [names], "not_submitted": {path: {"status", "reason"}}, "not_run", "unreached", "retry"}`;
  `retry` names the failed packages given with `--package`, which are built again though nothing changed.

- [x] **Step 1: Write the failing tests**
  - `test_choose`: a changed package with modules picks every macro that ran it; a changed library only the `main` macros that loaded it;
    packages rebuilt only through a header the smallest cover; the rest is in `not_run` and `unreached`.
  - `test_shared_header_edit`: `trackbase` changed (a library), `tpc` rebuilt; macro M, not `main`, is the only one that ran `tpc`: M is run.
  - `test_groups`: 22 specs that never ran make 6 jobs, none over 4 macros; 30 that took 110 s make one job; one that took 5000 s is
    alone; every spec is in exactly one job; specs of 4096 and 16384 MiB don't share a job when each limit fills jobs of its own.
  - `test_dag`: `build` is the parent of every macro job, and is absent with `build=False`; `RETRY <job> 1` for macro jobs and none for
    `build`; the final node is `NOOP` with the report as its `SCRIPT POST`, so no job is submitted for it.
  - `test_run_jobs` (`run_job` replaced): a spec with a `result.json` is skipped; one with a `started` file and no result goes last; one
    raising an exception doesn't stop the next, and the exit code is then 1; one whose `seconds` no longer fit the budget isn't
    started, exit 1; the first one always starts, even when its `seconds` exceed the budget.
  - `test_submit_files`: `getenv = False`; the environment holds `HOME` and the submitter's `LD_LIBRARY_PATH` (the clone's Python doesn't
    start without it) and no `PYTHONPATH`; `should_transfer_files = NO`; a macro job's memory request is the largest
    `memory_mib` in it plus 512, its `allowed_job_duration` is 8 hours, or its longest `seconds` if more, plus 1800 s; every `log` is
    under `/tmp/`; the build asks for 4 cores, 12 GB and 21600 s.
  - `test_dry_run_submits_nothing`: prints packages, macros and `condor: 1 build job, 6 macro jobs`; no `condor_submit_dag`, no run folder.
  - `test_nothing_to_build`: with nothing out of date, `build_all` runs on the node and the DAG has no build job.
  - `test_not_submitted`: no entry gives `not set up`, `skip` gives `skipped`, a problem of `table.problem` `skipped` with it, an
    unreadable file `no input`; none is submitted, all are in `run.json`.
  - `test_changed_without_a_full_run`: exit 2, one line saying to run the whole set first.
- [x] **Step 2: Run; expect** FAIL.
- [x] **Step 3: Implement `csdebug full run [--changed] [--package P] [--macro M] [--release R] [--dry-run]`.** Off the cluster: `setup.setup_problems`, exit 2.
  The macros copy is made once: `git clone` into `<commit>.part`, `git checkout <commit>`, rename. Release: `--release`, else
  `state.json`'s, else `stack.release()`. `changed` compares `own` with the last full run's `build.json`. A condor submit failure exits 2
  and says the run folder that was left. `condor_submit_dag -maxjobs 10`.
  - `groups`: sort by `memory_mib`, then longest first, then name; start a new job when the next macro would pass the target.
  - `run_jobs` writes `results/<name>/started` before each macro. The budget counts from its own start.
- [x] **Step 4: Run; expect** PASS. Stage.
- [x] **Step 5 (cluster; tell Brent):** with one trivial job in a DAG: does the site accept DAGMan's own node log, or must it be moved to
  `/tmp/` too; does the `NOOP` node's script run on the node and does the clone's Python start in it. If not, `csdebug full report`
  is run by hand instead.
  Found: a job's log must be under `/tmp/`, so the DAG has a new folder `/tmp/csdebug-full-<run>/` (mode 700); DAGMan's strict mode
  refuses its own log there, so `dagman.config` sets `DAGMAN_USE_STRICT = 0`. The `NOOP` node's script ran on the node, with the
  clone's Python. Tests of a DAG use `NOOP` nodes only: no one-second jobs on condor.
- [x] **Step 6: `--here`** (asked for by Brent): build, then `run_jobs`, on the node at low priority, nothing on condor. Works with
  the other options. Refused, exit 2, when the expected time is over an hour (a package's or macro's last time, else 120 s and
  900 s), or when another build holds the cache. It ends with the report (Task 9).

### Task 9: The report

**Files:** Create `csdebug/full/report.py`. Modify `csdebug/full/__init__.py` (`report [RUN]`), `csdebug/full/submit.py` (`--here` ends with the report), `README.md` (a "Full run" section). Test:
`tests/test_full_report.py`.

**Interfaces:**
- Consumes: `run.json`, `build.json`, `results/*/result.json`; `audit.load`, `audit.audit_path`, `audit.stub_text` and
  `audit.match(entries, hits, source="runtime")`, each finding counted once: how often it fires varies with the input.
- Produces: `merge(rundir: Path) -> Merged`; `markdown(merged: Merged) -> str`; `write_report(rundir: Path) -> int`.

- [x] **Step 1: Write the failing tests** (hand-written result files)
  - `test_same_finding_in_two_macros_is_one`: with both macros and their counts, and every line either macro saw it at; order: new first, then by package.
  - `test_first_line`: `ran 2 of 5 macros, 3 of 7 packages; 4 findings without a verdict, 1 of them new`. A finding with a `real`,
    `false-alarm` or `unsure` verdict in `audit/` isn't counted; a draft still is.
  - `test_lost`: a submitted macro without `result.json` is `lost` in the final report, also when others of its job have one; `csdebug full report`
    before the end instead says `2 of 3 macros still to come`.
  - `test_failed_build`: no `build.json`: the report says the build failed, names the packages left `unfinished`, and claims nothing else.
  - `test_package_status`: the best status over all macros with status `ran`, in the order of Global Constraints; one seen
    only in a macro that didn't end as `ran` says which.
  - `test_wording`: a package without findings reads `nothing found in 100 events of run 75391`; the text has no "clean", ends with what
    the tool can't see (logic bugs, use after free, leaks, uninitialised reads, writes past the end of heap arrays), and names
    `not_run` and `unreached`.
  - `test_stub`: `csdebug full report RUN --stub` appends an empty `[[hit]]` with `source = "runtime"` to its package's audit file for every
    finding without an entry, and a second time adds nothing; a finding outside every package is listed, not written.
  - `test_old_snapshots`: the report ends by naming the snapshots no kept run uses; nothing is deleted.
  - `test_last_full`: only a run with `whole` moves `last-full`; every report updates `history.json` for its macros and keeps the others.
- [x] **Step 2: Run; expect** FAIL. **Step 3: Implement.** `report` exits 0 when the report was written. **Step 4: Run; expect** PASS. Stage.
  Settled while building: `--final`, a file `ended` in the run folder, or a result for every macro makes a report final; the DAG passes
  `--final` and the run folder's path. "New" is measured against the last full run, which `findings.json` records as `since`.
  `run.json` gains `inputs` (run numbers). A macro that didn't end as `ran` adds to its history and never replaces it. A verdict is not
  carried over to a new message, as the sweep does: it could hide a new bug in the same file.

### Task 10: The 22 macros

**Files:** Modify `chains/full/macros.toml`. Test: `test_the_committed_table_loads` covers the format.

- [ ] **Step 1 (cluster, condor; tell Brent):** `csdebug full run --macro JetProduction/Fun4All_JetSkimmedProductionYear3.C` from start to end.
  Check that the report has the jet bug, or that the trial showed why not. Then two short macros in one job; remove that job
  and its retry by hand during the second macro: the first keeps its result, the second reads `lost`.
- [ ] **Step 2:** write the other 21 entries, a few at a time, from the list in `.superpowers/full-run/cov.txt`. Read each macro for what it writes
  and which collisions it is for before its entry. `--dry-run` accepts every entry or it has a `skip` reason.
- [ ] **Step 3 (cluster, condor; ask Brent first, with the job count from `--dry-run`):** run the 22. Then three of them at 1000 events (one jet, one tracking, one calorimeter); if any finding is
  new, raise the default and note it in the design.
- [ ] **Step 4:** Brent judges the findings in `audit/`, with the time spent noted, against the limits in the design (1 new real bug within 5 hours;
  stop at none and over 95% false after one round of noise fixes).

The remaining macros follow the same way, a few at a time, once the 22 have shown the tool is worth it.
