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

## Setup

```bash
git clone <this repository> coresoftware-debug-tools     # beside your coresoftware checkout
cd coresoftware-debug-tools
cp config.example.toml config.local.toml                  # optional: release, stack location, private names
python3 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements-dev.txt   # tests and hooks
.venv/bin/pip install --no-build-isolation --no-deps -e .   # the csdebug command (in .venv/bin; activate, or add it to PATH)
.venv/bin/pre-commit install                              # commit hooks: scrub, ruff (see .pre-commit-config.yaml)
```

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
