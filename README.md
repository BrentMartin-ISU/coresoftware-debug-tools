# Coresoftware Debug Tools

Bug hunting for [sPHENIX coresoftware](https://github.com/sPHENIX-Collaboration/coresoftware): the clang static
analyzer over every package of a coresoftware checkout, rebuilt bug cases that show what it can and cannot see, an
audit of every hit (a verdict per hit, kept in `audit/`), and a write-up of the lot.

It started in a personal tool branch (dev-tools, commit `40ebee4e9`) and is being reshaped into a tool anyone in the
collaboration can install and run.

## What it needs

Linux with the sPHENIX stack on CVMFS (an sPHENIX node, a VM or a Linux container): it uses the stack's LLVM 20
clang-tidy and the release headers. Python 3.12 or newer; nothing outside the standard library.
Windows: run everything inside WSL.
macOS: development without the stack (see Setup).

## Setup

```bash
git clone <this repository> coresoftware-debug-tools     # beside your coresoftware checkout
python3 coresoftware-debug-tools/install.py
```

`install.py` makes `.venv` in the clone, installs the hash-pinned development tools and the `csdebug` command into it,
installs the commit hooks (scrub, ruff), copies `config.example.toml` to `config.local.toml` (release, stack location,
private names; an existing one is kept) and reports the analyzer tools it finds. Run it again after a pull that
changes `requirements-dev.txt`; it is safe to rerun. It never installs system packages: it prints the line to run.
`csdebug` is in `.venv/bin`: activate the venv, or add that folder to PATH.

macOS (development): the fast tests, the hooks and `csdebug cases` work. `install.py` sets `STACK = "none"` and, when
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
