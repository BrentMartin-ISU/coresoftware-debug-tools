# Coresoftware Debug Tools

Bug hunting for [sPHENIX coresoftware](https://github.com/sPHENIX-Collaboration/coresoftware): the clang static
analyzer over every package of a coresoftware checkout, rebuilt bug cases that show what it can and cannot see, an
audit of every hit (a verdict per hit, kept in `audit/`), and a write-up of the lot. A runtime analyzer runs a
reconstruction chain on an sPHENIX node with runtime checks compiled in, and reports the errors it finds (see
"Runtime analyzer (cluster)").

It started in a personal tool branch (dev-tools, commit `40ebee4e9`) and is being reshaped into a tool anyone in the
collaboration can install and run.

## What it needs

Linux with the sPHENIX stack on CVMFS (an sPHENIX node, a VM or a Linux container): it uses the stack's LLVM 20
clang-tidy and the release headers. Python 3.12 or newer; nothing outside the standard library.
Windows: run everything inside WSL.
macOS: development without the stack (see Setup).
The runtime analyzer also needs an EL9 sPHENIX node (see its section): WSL or a VM with CVMFS is not enough.

## Setup

```bash
git clone <this repository> coresoftware-debug-tools     # beside your coresoftware checkout
python3 coresoftware-debug-tools/install.py
```

`install.py` makes `.venv` in the clone, installs the hash-pinned development tools and the `csdebug` command into it,
installs the commit hooks (scrub, ruff, basedpyright type check), copies `config.example.toml` to `config.local.toml` (release, stack location,
private names; an existing one is kept) and reports the analyzer tools it finds. Run it again after a pull that
changes `requirements-dev.txt`; it is safe to rerun. It never installs system packages: it prints the line to run.
`csdebug` is in `.venv/bin`: activate the venv, or add that folder to PATH.

macOS (development, macOS 13 or later: the type checker's Node has no older build): the fast tests, the hooks and `csdebug cases` work. `install.py` sets `STACK = "none"` and, when
LLVM 20 is missing, prints the `brew install llvm@20` line. `sweep` and the stack tests need the CVMFS stack (Linux).

Committing from Windows: install the hooks with a Windows `pre-commit` instead (`pre-commit install` in this folder);
the hooks build their own environments, so the same config works on both sides.

## Use (from the coresoftware checkout)

```bash
csdebug sweep --list-packages             # every package and its state
csdebug sweep --package offline/packages/trackreco
csdebug cases                             # the rebuilt cases (from any folder)
csdebug audit --rules                     # rule drafts for every package
csdebug writeup                           # docs/sweep/write-up.md (not committed)
csdebug <sub> --help                      # each one's options
```

Outputs (compile_commands.json, baselines, last runs) go to `~/.cache/csdebug/<checkout>-<hash>/`
(`$XDG_CACHE_HOME/csdebug` when that is set), one folder per checkout.

`csdebug runtime` runs on an sPHENIX node only: see "Runtime analyzer (cluster)" below.

## Runtime analyzer (cluster)

`csdebug runtime` rebuilds a chain's packages with runtime checks (UBSan and C++ assertions), runs the chain and
reports every runtime error by package and Fun4All module. It needs an EL9 sPHENIX node with the stack on CVMFS.
Builds and runs go into the clone's `out/` folder: clone where there is space, not in your home folder.

1. On the node, set up the stack, then clone this repository beside your coresoftware checkout and install it:

   ```bash
   source /cvmfs/sphenix.sdcc.bnl.gov/alma9.2-gcc-14.2.0/opt/sphenix/core/bin/sphenix_setup.sh -n ana
   git clone <this repository> coresoftware-debug-tools && python3 coresoftware-debug-tools/install.py
   source coresoftware-debug-tools/.venv/bin/activate
   ```

   `csdebug` runs on the newest `ana` release, whatever release the shell has. To pin one, set `SPHENIX_RELEASE` in
   `config.local.toml`.

2. Go to your coresoftware checkout:

   ```bash
   cd <your coresoftware checkout>
   ```

3. Prove the checks work on this node. This runs the rebuilt bug cases (from any folder):

   ```bash
   csdebug runtime --cases
   ```

   It ends with `runtime cases: N ok, 0 failed`. Exit 0: all ok. Exit 1: a case failed. Exit 2: the cases could not run.

4. Edit the values block at the top of `../coresoftware-debug-tools/chains/kfp/Fun4All_HF.C` (marked
   `values: edit here`): the streaming-DST list, the kappa CSV and its first and last run. Use absolute paths.
   See [chains/README.md](chains/README.md).

5. Run the chain. This runs 10 events of the list:

   ```bash
   csdebug runtime --chain kfp -- 10
   ```

   Everything after `--` goes to the macro. A string needs its C++ quotes: `-- 10 '"/path/my.list"'`.
   `--package <path>` (repeatable) also rebuilds that package. The other chain is `--chain jets`.

6. Read the results in `out/<checkout>-<hash>/runtime/runs/<time>/` (in the clone): `findings.json` (the findings),
   `root.log` (the macro's output) and `ubsan.*` (the raw reports). The run prints the folder and a summary.
   The canary is a planted error: `canary: reported` means the checks were active.

   | Status | Meaning |
   | --- | --- |
   | `checked` | The checked build was loaded, and at least one of its Fun4All modules ran (if it has any). |
   | `checked (ran: unknown)` | The checked build was loaded. The macro did not say which modules ran. |
   | `loaded, no module seen running` | The checked build was loaded, but none of its Fun4All modules ran. Its lack of findings says little. A package with only Geant4 detectors always reads this way: they run inside `PHG4Reco`, which does not list them. |
   | `release copy loaded` | The release's library ran instead, or as well. Not checked. |
   | `not loaded` | One of its libraries was never loaded. |
   | `unknown (...)` | The run cannot tell. The reason is in brackets, for example that the macro ended early. |
   | `headers only, via <package>` | Not rebuilt. A report in one of its headers came through `<package>`. |

   `MIXED: N headers differ from the release` means the checkout and the release differ. Findings are then marked
   `suspect`.

   Exit codes:
   - 0: the run finished, the canary reported, and every package is `checked`, `checked (ran: unknown)`,
     `loaded, no module seen running` or `headers only`. Read the count: 0 does not mean there are no findings.
   - 1: not proven. The canary is missing, a package is `release copy loaded`, `not loaded` or `unknown`, the macro
     failed, crashed or timed out, or `findings.json` could not be written. The findings so far are still printed.
   - 2: the run could not start (setup, build or chain file). The line says why.

## Full run (cluster)

`csdebug full run` builds all of coresoftware with the runtime checks once, keeps that build up to date, runs unedited
macros from [sPHENIX-Collaboration/macros](https://github.com/sPHENIX-Collaboration/macros) in a few condor jobs and
merges everything into one report. It needs the node set up as above, and runs from your coresoftware checkout. The
macros it knows are listed in [chains/full/macros.toml](chains/full/macros.toml). Everything it writes is in the
clone's `out/<checkout>-<hash>/full/`.

```bash
csdebug full run --dry-run        # what would be built and run, the condor jobs and the expected time; starts nothing
csdebug full run                  # the whole set
csdebug full run --changed        # only what packages changed since the last full run ask for
csdebug full run --macro M        # just this macro (repeatable); --package P: what asks for that package
csdebug full run --here --macro M # on this node, nothing on condor (refused when it should take over an hour)
csdebug full report [RUN]         # the report of the newest run, or of a run id or run folder
```

`--changed` and `--package` need one full run first.

The report is `runs/<time>/report.md` (to read) and `findings.json` (for tools): findings, new ones first, then what
each macro did and what each package's run showed. A run writes it itself when it ends. `csdebug full report` before
then says how many macros are still to come. `--final` says the run is over, so a macro without a result is `lost`.
"New" means: without a verdict, and not in the report of the last full run. `quieted` counts the reports left out as
known noise, by rule (`NOISE` in [csdebug/runtime/report.py](csdebug/runtime/report.py) says why for each).

`csdebug full report RUN --stub` adds an empty entry to `audit/` for every finding without one; write the verdicts
there (see [audit/README.md](audit/README.md)). A finding outside every package is listed, not written.

The report names build snapshots that nothing uses any more. It never deletes them.

No finding does not mean no bug: the checks cannot see logic bugs, use after free, leaks, uninitialised reads, or
writes past the end of heap arrays.

## Tests

```bash
.venv/bin/python -m pytest -q -m "not stack"   # seconds, no stack needed (what CI runs)
.venv/bin/python -m pytest -q -m stack         # the real stack (minutes)
```

## Data rule

Nothing from real data goes in this repository: no results, counts or logs from real runs, no private hosts or access
details. Verdicts on the public code are fine, and so is the CVMFS repository path. The scrub check enforces it.

## AI Discloser

Use of agentic coding was done during the development of these tools, however, verification and quality are of deep importance. All issues are my own and I will correct them as they are detected. Note, these are prototypes and should be treated as such.
