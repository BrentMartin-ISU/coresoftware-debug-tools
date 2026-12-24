# Full run: the runtime analyzer over all of coresoftware

**Status (2026-12-24): design approved by Brent, not built.** Items marked *(call)* were settled while writing and
approved with it. Design exam done the same day; what it changed is marked *(exam)*. Changed later that day, by Brent: macros share
condor jobs, marked *(grouped)*.

## Why

`csdebug runtime` finds real bugs, but one chain at a time, from a macro edited by hand, with every package rebuilt
each time. The full run points it at all of coresoftware: every package built with the checks, every macro of the
public macros repository that can run, one report. It should find real bugs with little of Brent's time per macro.

Two uses: the whole set after a major change, and a small set (the changed packages) day to day.

## Goals

- Build once, then rebuild only the packages that are out of date.
- Run the macros **unedited**, from a pinned copy of `sPHENIX-Collaboration/macros`.
- Few condor jobs of useful length: macros run in groups, one after another *(grouped)*. A macro that fails, hangs or runs out of
  memory still costs only itself.
- One report: each bug once, with the macros that hit it.
- Say plainly what was *not* covered: macros that didn't run, packages nothing reached.
- Every result is tied to the exact build, macro commit, release and input that made it.

## Non-goals

- Bugs in the macros themselves: ROOT interprets them, so they carry no checks.
- Checking physics output. The macros' own output files are thrown away.
- Replacing coresoftware's build (`packages.txt`, the dynamic makefiles). That is its own project; this one only
  works out an order from the `Makefile.am` files as they are.
- Tests for packages no macro uses. The report names them; reaching them is later work.
- AddressSanitizer, local runs, the merged static + runtime report.

## What would make it a failure

- An empty or broken run that reads as clean.
- A findings list so long or repetitive that Brent stops reading it.
- A table of macros that needs constant upkeep.

## What we know (measured 2026-12-23 and 2026-12-24)

| Fact | Number |
|---|---|
| Packages with a build | 138 |
| Macro files that use Fun4All | 119, 6 of them without a function named after the file (4 helpers, 2 with another name) |
| Packages whose modules some macro creates | 79 |
| Macros needed to reach those 79 | 22; `Fun4All_G4_sPHENIX.C` alone up to 45 |
| Packages with modules that no macro creates | 32 |
| Full build, one package at a time, 2 compile jobs | 3 h 15 min |
| Same, two packages at a time | about 1 h 40 min (estimate) |
| Longest dependency chain, the floor for any number of packages at a time | 82 min |
| Most memory for one package | 4.9 GiB (`trackreco`) |
| Installed size | 2.3 GB |
| Out of date after a typical day / week of coresoftware changes | 3 / 31 packages (18 / 98 min, one at a time) |

The macro counts come from reading text, so modules behind a switch that is off are counted too. The first runs replace
them with what really ran.

## Approaches considered

1. **A build cache, then unedited macros in condor jobs (picked).** Failures stay separate, groups run at the same time,
   nothing to re-merge when the macros repository changes. Cost: the checks must be added from outside, which
   needs a trial (step 1).
2. **An edited copy of each macro, as `chains/` does now.** Known to work. But over a hundred copies would drift from the
   originals and each needs hand edits. Kept only as the trial's fallback, with the blocks inserted by the tool.
3. **One long job: build everything in memory, then run every macro.** No cache to keep correct. But it pays for the
   3-hour build every time, and one bad macro can take down the rest. Dropped by Brent on 2026-12-23.

## How it works

```
csdebug full run            on the node: check the setup, inputs and what is out of date, then submit
   |
   +-- build job            rebuild the out-of-date packages, two at a time; save a snapshot
   |      |
   |      +-- macro job     about an hour of macros, one after another
   |      +-- macro job     the next hour's worth
   |      +-- ...           all using that snapshot
   |      |
   +-- report               merge, on the submitting node, also when some macros failed
```

Condor's own DAGMan does the ordering, so there is no scheduler of ours. All code is Python, standard library only.

### Commands *(call)*

| Command | Does |
|---|---|
| `csdebug full run` | the whole set |
| `csdebug full run --changed` | packages whose own files changed since the last full run, and the macros that use them |
| `csdebug full run --package P` / `--macro M` | the same for named packages, or just these macros (repeatable) |
| `csdebug full run --dry-run` | prints what it would build and run, in how many condor jobs and the expected time; submits nothing |
| `csdebug full run --here` | the same on this node, macros one after another at low priority, nothing on condor; refused when it should take over an hour |
| `csdebug full report [RUN]` | the merged report; before the end it says how many macros are still to come |

`csdebug runtime` stays as it is: the tool for one chain on the node.

Which macros `--changed` and `--package` pick, from what earlier runs recorded *(call)*:

- for a package with Fun4All modules, every macro in which one of them ran;
- for a library-only package (`trackbase`), the macros among the 22 that loaded it, since nearly every macro does;
- for packages rebuilt only because a header elsewhere changed, the smallest set of macros in which each of them that has
  modules ran *(exam)*. Their libraries hold the new inline code too, so testing only the package that owns the header would
  miss it. Example: editing `trackbase/TrkrDefs.h` rebuilds 42 packages, 38 with modules; about 5 macros cover the 25 that
  any macro uses.

The report then names what was affected but not run: the other macros that use a rebuilt package, and the rebuilt packages
no macro reaches *(exam)*.

"The last full run" is the last run of the whole table whose report was written, whatever its macros did. Smaller runs
don't replace it.

### The build cache

- **A frozen copy of the source.** `full run` copies the checkout as it is at that moment, uncommitted edits included,
  into `out/` (about 32 MB), and builds from the copy *(call)*. You can go on editing or switch branches while a run
  waits or builds, `autogen.sh` no longer writes into your checkout, and the report finds its lines in the same copy.
- **Out of date** means one of these changed, compared by content and not by date: the package's own files; a header it
  reaches in another package, directly or through other headers; the check flags or csdebug's own check files; the
  release; or whether a package it links is ours or the release's copy. A branch switch therefore rebuilds only what differs.
- **Order:** first the headers of every out-of-date package are installed, then packages compile in the order of the
  libraries their `Makefile.am` links. This is how coresoftware's own `build.pl` does it, and it is needed: some packages
  include each other's headers in a loop, but no libraries link in a loop. A link loop stops the build with its names.
- **Release:** the cache is tied to one release and keeps it until `--release` names another, which rebuilds
  everything *(call)*. Following the newest weekly release would rebuild everything each week.
- **Two folders.** Packages always build into one `current` folder. After a build, its files are hard-linked (not copied)
  into a snapshot, and macro jobs use only snapshots, so a new build can't change libraries under a running job. For
  that, a package's old files are deleted before its new ones are installed, never written over; this also clears
  headers that no longer exist.
- **A stopped build is never trusted.** A package is marked unfinished before it starts and finished only after its libraries
  pass the "has the checks" test. Condor killing the job leaves it marked unfinished, so it is rebuilt.
- **A package that doesn't build** doesn't stop the others. Its users link the release's copy, and the report marks both.
- **First fill:** a full build as a condor job, about 1 h 40 min. The build of 2026-12-23 is **not** taken over *(Brent, 2026-12-24;
  this replaces the decision of 2026-12-23)*: 32 of its packages (78 of its 195 minutes) would be rebuilt anyway, because they
  failed or linked the release's copy of one that did, and its files point at the live checkout instead of the frozen
  copy. It serves the trial, and can be deleted after the first fill.
- **Snapshots** are kept while a run that used them is kept. The tool lists old ones; it deletes none by itself *(call)*.
- **One build at a time** per checkout; a second one waits. The lock has to hold between machines, which the trial tests from a
  condor worker. `csdebug runtime` isn't affected: it builds in the live checkout, the cache in its own copy.
- **The build job** asks for 4 cores, 12 GB (two packages at the measured worst of 4.9 GiB) and 6 hours *(call)*.

Known build problems, handled by a short per-package exception list:

| Package | Problem | Handling |
|---|---|---|
| `trackbase_historic`, `NodeDump` | the `vptr` check needs a library they don't link | built without that one check |
| `g4dst` | "no checks" although its only source is empty | a library with no code is accepted |
| `offline/QA/Calorimeters/caloTreeGen` | installs the same library as `offline/packages/caloTreeGen`, which the release builds | not built, and the report says so |
| `g4jets` | stops on a CLHEP warning when `phhepmc` is in our install folder | release's copy, until a one-line coresoftware PR |

### Adding the checks from outside

Most macros end with `gSystem->Exit(0)`, so nothing after them would run. Instead ROOT is started with a small script
first and the macro second. The script loads the canary (the deliberate error that proves the checks are on) and registers a
**watcher**: a Fun4All module that does nothing to the data and writes down, in a file of its own:

- how many events it saw;
- each module's name, C++ class and whether it spent any time;
- which libraries were loaded, and from where;
- whether `End()` was reached.

Geant4 detector subsystems hang below `PHG4Reco`, not in Fun4All's own list, and `PHG4Reco` offers no way to list them. The
watcher can only show that their library was loaded, and the report says that.

The watcher is registered before the macro's own modules, so it sees every event, also ones a later module rejects, and its
`End()` runs first. It writes as it goes, so a crash or a time limit still leaves a record.

The macro's `common/` includes come from the pinned copy, ahead of the release's.

### The macro table

One committed file, `chains/full/macros.toml`: the macros repository's commit, then one entry per macro.

```toml
[[macro]]
path = "JetProduction/Fun4All_JetSkimmedProductionYear3.C"
args = { nEvents = "{events}", fname = "{file:DST_CALOFITTING}" }
input = "auau"        # one of the runs below
events = 100          # optional, as are time and memory limits
```

- `{file:TYPE}` becomes that run's file of that type, `{list:TYPE}` the path of a list file naming them. Raw data is
  `raw:tpc`, or `raw:tpc/ebdc00_0` for one part of the detector. A macro that reads a fixed file name
  (`gl1daq.list`) names it in the entry, and the tool puts the list in the job's folder under that name.
- A macro without an entry is reported as **not set up**, so the full number is always visible.
- **Writing outside the job's folder:** 5 of the macros have a default output folder on shared disk and 12 run shell commands
  (mostly making folders). The tool refuses such a macro until its entry passes a local output folder or says why it is safe
  (`reviewed = "..."`). One with a fixed shared path in its body (`Fun4All_TrackFitting.C`) is skipped. This is a text
  check, not a wall: each macro is also read when its entry is written.
- A macro that can't run as it is gets an entry with a `skip` reason, which the report shows.
- Arguments are given **by name** *(exam; settled in the plan)*. Those the entry doesn't name keep the macro's own default, so
  an argument added in the middle upstream can't take another one's value, and a renamed or removed one is refused.
- Moving to a newer macros commit is a deliberate edit; the tool then names entries whose file is gone.
- Never an event count that means "all" (often 0): the tool refuses it.

### Inputs

| Name | Run | Used for |
|---|---|---|
| `pp` | 79513 | the default; every DST type, all streaming files |
| `auau` | 75391 | Au+Au; no triggered-event files |
| `auau-triggered` | 68114 | Au+Au triggered-event files; no tracking |
| `raw` | 79983 | raw files: GL1 and two of the 48 TPC parts |
| none | | simulation macros that generate their own events |

- The production of each file type (`pro001_pcdb001_v001` for the calorimeter files) is written in the table, because most types
  have several and the choice changes the result.
- A macro is paired with the kind of collision it was written for; its physics switches are not edited.
- Segment 0 only. The file lists are looked up once by run number and saved in `out/`, never committed.
- Before submitting, each file is opened with a time limit. A macro whose files are missing or unreadable is marked
  **no input** and not submitted.
- **Raw data (changed 2026-12-24):** run 80568 was first, but its GL1, MVTX and TPC raw files are 16 KB, with no real data.
  No physics run still has real raw files of every tracking detector on disk, so 79983 is used: GL1 and TPC parts 00_0
  and 14_0. The raw-data tracking macro skips a detector without a list, so combining the detectors from raw files isn't
  covered. The two GL1 macros use the `pp` run.
- **Not covered at first:** macros needing cosmics, laser, simulated hits or a calibration step's output. They are marked
  "no input" and get their own runs later.

### The macro jobs

- Events *(call)*: 100 for data, 5 for simulation, changed per macro in the table. The known jet bug was found with 1000, so
  the trial tries both. **100 is not proven enough** *(exam)*: step 4 runs three macros at 100 and at 1000. If 1000 finds anything
  more, the default goes up.
- Limits *(call)*: 2 hours and 8 GB to start. Each job records its peak memory, and later limits come from that.
- **Grouping** *(grouped)*. One job per macro would load the condor server with many short jobs: the first trial macro took under two
  minutes. So a job runs several macros one after another, up to about an hour of expected time. The expected time is what the
  macro took in its last run, or 15 minutes when it never ran: the 22 macros start as about 6 jobs. Macros with
  similar memory limits share a job, since the job must ask for the largest.
- Inside a job each macro keeps its own process, time limit, memory limit, scratch folder and result, written as soon as it ends. A
  crash therefore doesn't touch the next macro.
- A job lasts at most 8 hours, and starts a macro only if that macro's full time limit still fits.
- `full run` prints the number of jobs before it submits. At most 10 run at once.
- **No other small jobs** *(grouped)*. The report is merged on the submitting node, which takes seconds. When nothing is out of date
  there is no build job either: the node makes the snapshot.
- The first job tests that a worker can read the snapshot and inputs and write to `out/`.
- Each macro works in its own folder in the job's scratch space. Only the findings, the watcher's file and the logs come back.
- `root.log` and the check logs are capped at 64 MiB each: the start and the end are kept, and the report says when
  something was cut. Condor's disk limit stops anything worse.
- One automatic retry, when condor lost the job or its 8 hours ran out. It runs only the macros without a result, those already
  started once last, so one that kills the job can't block the others.

### The report

`report.md` to read and `findings.json` for tools, both in `out/`. In this order:

1. **One line:** macros run of the total, packages run of the total, findings without a verdict yet, and how many of those
   are new since the last full run. Old unjudged ones are always in it, so "0 new" can't hide them *(exam)*.
2. **Findings,** new ones first, grouped by package. The same place and message is one finding, however many macros
   hit it; the macros and their counts are listed with it. One in a package with mixed headers is marked suspect, as today.
3. **Macros:**

| Status | Means |
|---|---|
| ran | saw every event asked for, reached `End()`, exit 0, canary reported |
| cut short | ended normally with fewer events than asked for: a module stopped the run, or the input ran out |
| stopped early | hit the time or memory limit; its findings still count |
| failed | crash, nonzero exit, or `End()` not reached |
| no events | ended normally but processed none: **not** a clean run |
| not checked | the canary didn't report |
| no input, skipped, not set up | never submitted, with the reason |

4. **Packages:** ran; loaded, no modules of its own (a library); loaded, but no module seen running; never loaded; release's
   copy; didn't build.

The report never says "clean" *(exam)*. For a package that ran, or a library that was loaded, in a macro with status *ran*,
it says what was tested: "nothing found in 100 events of run 75391". Libraries are counted apart, because a loaded one may
have had little of its code used. A module can also run on every event and return early each time, and nothing here
shows that.

It always ends with what this tool can't see: logic bugs, use after free, leaks, uninitialised reads, and writes past the end of
heap arrays. Of the six known bugs in the runtime analyzer's design, it can see one.

**Known gap:** an unedited macro ignores an error returned by a module's `End()`, and the watcher, whose `End()` comes first,
can't see it. The macro then still reads as *ran*.

Reports, logs and file lists stay in the git-ignored `out/`; nothing from a real run is committed. The table and the run
numbers may be public.

## Order of work

1. **Trial, before anything else:** on the node, two unedited macros with the start script and the watcher, using the
   build of 2026-12-23: `Fun4All_G4_sPHENIX.C`, and `Fun4All_JetSkimmedProductionYear3.C` on `auau`. The second reads one DST_CALOFITTING file,
   calibrates it itself and runs the filter with the known jet bug. The macro `chains/jets` came from can't serve: it needed
   physics edits for our input. The trial passes when the canary reports, the
   watcher's file is complete despite `gSystem->Exit`, and the module list matches what the macro registered. If it
   fails, the tool inserts the blocks into a temporary copy instead; the rest of the design stands.
2. The build cache, tried by changing one package.
3. One macro through condor from start to end, then the merged report. Then two short ones in one job.
4. The 22 macros that reach the most packages, simulation first, and the 100 against 1000 events check.
5. The remaining macros, a few at a time.

Each step is useful by itself, and Brent sees the results before the next.

## Done when

- The jet bug at `StreakSidebandFilter.cc:83` is found by an unedited macro, in a checkout that still has it.
- Editing the checkout during a run changes nothing in that run.
- A second run with nothing changed builds nothing. A change to one package's `.cc` rebuilds that package only.
- A job killed in the middle, an empty input list and a missing canary each show up in the report as what they are. The macros that
  job had finished keep their results.
- Every one of the 22 macros has a status and a reason.
- Editing one inline function in a shared header runs macros for the packages rebuilt because of it, and the report names
  the rest.
- Every finding of the first full run has a verdict from Brent: real, false or unsure.

**Worth sharing or stopping** *(exam; set before the first run)*:

- Worth sharing: at least 1 new real bug (not the jet bug) within 5 hours of Brent's reading.
- Stop: the 22 macros give no new real bug, and over 95% of the findings are still false after one round of noise fixes.

## Accepted risks

| Risk | What would settle it |
|---|---|
| 100 events may be too few | the 100 against 1000 check in step 4 |
| Hard links and the build lock are untested between condor workers | the trial, step 1; if either fails, each run gets a full copy (2.3 GB) |
| A module that returns early on every event reads as "ran" | nothing in this design; only the report's wording limits it |
| An error from a module's `End()` goes unseen | nothing in this design |
| The unedited macros may not run with the checks added from outside | the trial, step 1 |

## Left to the builder

The watcher's file format, module names inside `csdebug/`, how DAGMan's files are written, how package files are
hashed, and the tests, as long as each status above has one that runs without the cluster.
