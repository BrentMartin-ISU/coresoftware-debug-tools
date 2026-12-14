# Two-command setup (Linux/WSL and macOS)

## Why

Setup is five README steps today (copy the config, make a venv, install the pinned tools, install csdebug, install
the hooks). A collaborator, or Brent on a Mac, should get from nothing to a working `csdebug` and commit hooks with
two commands:

```bash
git clone <repo> coresoftware-debug-tools
python3 coresoftware-debug-tools/install.py
```

## Goals

- One install command, the same on Linux, WSL and macOS.
- Safe to run again: it repairs or updates and never overwrites `config.local.toml`.
- macOS works for development: editing, the fast tests (`-m "not stack"`), the hooks and `csdebug cases` with Homebrew's
  LLVM 20, so a collaborator on a Mac can work alongside Brent on Linux/WSL with the same pins and hooks.
- Easy to expand: each step is one small function in a single ordered list, so adding a step (or an OS difference)
  means writing one function and adding one line to the list.

## Non-goals

- Running `sweep` or the stack tests on a Mac (there is no CVMFS stack there).
- Installing system packages. The script never runs `brew` or `apt`. It prints the exact line to run instead.
- Native Windows. The script tells you to run it inside WSL and exits. Committing from Windows keeps the README's note
  about a Windows `pre-commit`.

## Anti-goals

- A second copy of the install logic that drifts from the first (no separate shell script per OS).
- Unpinned installs: the hash pinning in `requirements-dev.txt` stays.
- New run-time dependencies. `install.py` uses only the standard library.

## Approaches

1. **One `install.py` (picked).** Python, the language the repo already uses. The OS differences come to a few `if`
   lines. Brent prefers no bash.
2. Two shell scripts (`setup-linux.sh`, `setup-mac.sh`). Simple to read line by line, but the two copies would drift,
   and it adds bash.
3. A Makefile target. It needs make and hides the steps in make syntax. It does not help on a Mac any more than (1)
   does.

## What install.py does, in order

1. It checks for Python 3.12 or newer and refuses older versions, naming the version it found. On Windows (not WSL) it
   says to use WSL and exits.
2. It creates `.venv` beside itself if it is missing.
3. It runs `.venv` pip with `--require-hashes -r requirements-dev.txt`, then
   `--no-build-isolation --no-deps -e .`, both from the clone's folder, whatever the current directory is.
4. It runs `.venv/bin/pre-commit install`.
5. If `config.local.toml` is missing, it copies `config.example.toml`. On macOS the copy gets `STACK = "none"`
   uncommented. An existing `config.local.toml` is never touched.
6. It checks the tools and reports each one, without failing:
   - Linux: is the CVMFS stack present (`settings.setup_script`)?
   - macOS: are `clang-tidy` and `run-clang-tidy` on PATH? If not, it prints `brew install llvm@20` and the PATH line
     to add.
7. It prints what to run next: activate the venv or add `.venv/bin` to PATH, then `csdebug --help`.

Each step prints one line saying what it did or skipped. Any failed command stops the script with its exit code.

## macOS pins

`requirements-dev.txt` lists only Linux wheels for ruff and pyyaml, so `--require-hashes` refuses them on a Mac. Add
the macOS wheel hashes (arm64 and x86_64; pyyaml for CPython 3.12, 3.13 and 3.14 — 3.13 is Homebrew's common Python,
so its Linux wheel is added too) next to the Linux ones, the same way the
existing ones were generated, and update the header comment to say so.

## Docs

- README "Setup" becomes the two commands, plus a line on what `install.py` does and the Mac limits.
- The install comments at the top of `pyproject.toml` and `requirements-dev.txt` point to `install.py`.

## Tests

- Fast unit tests (no network, no venv) for the parts that make decisions: the config copy (STACK filled in on macOS,
  an existing file left alone) and the tool report for each OS (the platform is passed in, not read).
- CI gains one step that runs `python install.py` on ubuntu-24.04, so the real path is exercised. A macOS CI job is
  left to the builder: add it only if it stays under a minute.

## Left to the builder

- How the script is split into functions, and the exact wording of its messages.
- Whether the macOS PATH hint names `/opt/homebrew` or asks `brew --prefix llvm@20`.
