# Two-command setup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `git clone` + `python3 install.py` gives a working `csdebug`, pinned dev tools and commit hooks on Linux, WSL
and macOS.

**Architecture:** One standard-library script, `install.py`, at the repository root. It runs an ordered list of small
step functions from the clone's folder. The few OS differences take the OS name as a parameter, so tests can pass it
in. `requirements-dev.txt` gains macOS wheel hashes so the hash-pinned install works on a Mac.

**Tech Stack:** Python 3.12+ standard library (`venv`, `subprocess`, `shutil`, `platform`), pytest, GitHub Actions.

**Spec:** `docs/design/2026-12-14-two-command-setup.md`

## Global Constraints

- Python 3.12 or newer. `install.py` imports only the standard library, plus `csdebug.settings`, which is also
  standard library only.
- The script never runs `brew`, `apt` or `sudo`. It prints the line to run instead.
- An existing `config.local.toml` is never modified.
- Native Windows (`platform.system() == "Windows"`) is refused with a message to use WSL. WSL reports `"Linux"`.
- All paths come from `ROOT = Path(__file__).resolve().parent`. Every subprocess runs with `cwd=ROOT`, takes a list
  of arguments and never uses a shell.
- Hash pinning stays: `--require-hashes` on every pip install of `requirements-dev.txt`.
- **No commits by Claude.** Each task ends with the files staged by path (`git add -- <paths>`). Brent reviews and
  commits. Before writing each task's files, show Brent the diff and wait for his yes.

## Review Focus

1. **Running it from another folder** (`python3 coresoftware-debug-tools/install.py`): every path and every
   subprocess resolves against the clone, never the current directory. Task 3's CI step runs it from `/`.
2. **Running it a second time**: no error, the existing venv is reused and `config.local.toml` is kept. Task 2 tests
   this for the config. Task 3's CI runs the script twice.
3. **A half-made `.venv`** (the folder exists but has no `bin/python`, for example after an interrupted first run):
   the venv is created again instead of failing on a missing pip. This belongs to Task 2's `step_venv`.
4. **Homebrew's Python 3.13** on a Mac: pip finds a pinned pyyaml wheel for it. Task 1 pins cp312, cp313 and cp314 on
   both OSes.
5. **A clone path with spaces** (common on a Mac, for example `~/Documents/My Work/`): works, because subprocesses take
   argument lists. Task 2's tests use a `tmp_path` subfolder that has a space in its name.

---

### Task 1: macOS pins in requirements-dev.txt

**Files:**
- Modify: `requirements-dev.txt` (the `pyyaml` and `ruff` lines, and the header comment)

**Interfaces:**
- Produces: a `requirements-dev.txt` that `pip install --require-hashes` accepts on Linux x86_64 and on macOS arm64
  and x86_64, for CPython 3.12, 3.13 and 3.14.

- [ ] **Step 1: Show that it fails today.** In a new empty scratch folder, run
  `pip download --require-hashes --no-deps --only-binary=:all: --platform macosx_11_0_arm64 --python-version 3.12 -r requirements-dev.txt -d <scratch>`.
  Expected: FAIL. The wheel pip picks for ruff or pyyaml has a hash that isn't listed.
- [ ] **Step 2: Collect the hashes.** Read the `digests.sha256` of every macOS wheel from PyPI's JSON
  (`https://pypi.org/pypi/ruff/0.17.7/json` and `https://pypi.org/pypi/pyyaml/6.0.4/json`, under `urls`):
  - ruff: every `macosx_*` wheel.
  - pyyaml: the `cp312`, `cp313` and `cp314` `macosx_*` wheels, plus the `cp313` `manylinux` x86_64 wheel.

  Append each hash as another `--hash=sha256:…` on that package's line.
- [ ] **Step 3: Update the header comment.** Change "hash-pinned, Linux" to "hash-pinned, Linux x86_64 and macOS
  (arm64, x86_64)". Say that pyyaml carries its CPython 3.12–3.14 wheels for each, and that the hashes come from
  PyPI's JSON `digests`.
- [ ] **Step 4: Verify.** Repeat Step 1 for `macosx_11_0_arm64` and `macosx_10_13_x86_64` (use the tag the wheel
  names) with `--python-version` 3.12, 3.13 and 3.14, and for `manylinux2014_x86_64` with 3.12 and 3.13. Expected:
  every run downloads with no hash error.
- [ ] **Step 5: Stage.** `git add -- requirements-dev.txt`

### Task 2: install.py

**Files:**
- Create: `install.py`
- Test: `tests/test_install.py` (loads `install.py` with `importlib.util.spec_from_file_location`, since it isn't
  part of the package)

**Interfaces:**
- Consumes: `csdebug.settings.load_config`, `csdebug.settings.setup_script` (existing).
- Produces:
  - `ROOT: Path`
  - `check_python(version: tuple[int, int], system: str) -> str | None`: an error message, or `None` when the version
    and OS are supported.
  - `make_config(root: Path, system: str) -> str`: copies `config.example.toml` to `config.local.toml` when the
    target is missing and returns a one-line status.
  - `tool_report(system: str, which=shutil.which, exists=os.path.exists) -> list[str]`: report lines that never fail.
  - `STEPS: list[tuple[str, Callable[[Path, str], str]]]`: each step takes `(root, system)` and returns its status
    line.
  - `main() -> int`: the exit code.

- [ ] **Step 1: Write the failing tests** in `tests/test_install.py`. `root` is a `tmp_path / "my clone"` holding a
  copy of the real `config.example.toml`.
  - `test_old_python_refused`: `"3.11" in check_python((3, 11), "Linux")`
  - `test_windows_sent_to_wsl`: `"WSL" in check_python((3, 12), "Windows")`
  - `test_supported`: `check_python((3, 12), "Linux") is None and check_python((3, 14), "Darwin") is None`
  - `test_config_copied_on_linux`: the copy's text equals the example's text.
  - `test_config_mac_uses_tools_on_path`: after `make_config(root, "Darwin")`,
    `load_config(root / "config.local.toml")["STACK"] == "none"`.
  - `test_existing_config_untouched`: write `SPHENIX_RELEASE = "x"\n`, run `make_config` for both OSes and check the
    bytes are unchanged.
  - `test_mac_missing_llvm_hint`: `tool_report("Darwin", which=lambda n: None)` has a line containing
    `brew install llvm@20` and one containing `brew --prefix llvm@20`.
  - `test_mac_llvm_present`: with `which=lambda n: "/x/" + n`, no line contains `brew install`.
  - `test_linux_without_stack_is_reported`: `tool_report("Linux", exists=lambda p: False)` has a line that names the
    stack and does not raise.
  - `test_steps_in_order`: `[n for n, _ in STEPS] == ["venv", "dev tools", "csdebug", "hooks", "config", "tools"]`
- [ ] **Step 2: Run them and watch them fail.** Run `.venv/bin/python -m pytest -q tests/test_install.py`.
  Expected: FAIL, because `install.py` doesn't exist yet.
- [ ] **Step 3: Write `install.py`.**
  - Top docstring: the two setup commands, what the script does, and how to add a step (write a function, add one line
    to `STEPS`).
  - `step_venv`: if `.venv/bin/python` is missing, run `venv.EnvBuilder(with_pip=True).create(root / ".venv")`, so a
    half-made `.venv` is repaired (Review Focus 3).
  - `step_dev_tools` and `step_csdebug`: run `.venv/bin/python -m pip install`, using exactly the flags README uses
    today.
  - `step_hooks`: `.venv/bin/pre-commit install`.
  - `step_config`: calls `make_config`. On macOS it replaces the example's exact line
    `# STACK = "/cvmfs/sphenix.sdcc.bnl.gov/alma9.2-gcc-14.2.0"` with `STACK = "none"`. If that line isn't there, it
    raises `RuntimeError` naming `config.example.toml`, so a changed example fails loudly instead of being silently
    copied unchanged.
  - `step_tools`: joins the lines from `tool_report`.
    - macOS: it checks `clang-tidy` and `run-clang-tidy`.
    - Linux: it checks `settings.setup_script(settings.load_config())`. If the stack is missing, the line says that
      `sweep` and the stack tests need it and that `cases` can run with `STACK = "none"`.
  - `main`:
    1. Calls `check_python(sys.version_info[:2], platform.system())`, prints any error and returns 1. It does this
       before importing `csdebug.settings`, by inserting `ROOT` into `sys.path`.
    2. Runs `STEPS` in order, printing `name: status` for each.
    3. Stops on `subprocess.CalledProcessError` and returns its return code.
    4. Ends by printing the next commands (`source .venv/bin/activate` or add `.venv/bin` to PATH, then
      `csdebug --help`).
  - The file ends with `if __name__ == "__main__": sys.exit(main())`.
- [ ] **Step 4: Run them and see them pass.** Run `.venv/bin/python -m pytest -q tests/test_install.py`, then the fast
  suite `.venv/bin/python -m pytest -q -m "not stack"` and `ruff check . && ruff format --check .`.
  Expected: all pass. Report the timings.
- [ ] **Step 5: Real run in WSL.** In a fresh clone in a scratch folder whose path contains a space, run
  `python3 "<scratch>/my clone/install.py"` from the scratch folder, then run it again. Expected:
  - Both runs exit 0.
  - The second run reuses the venv and keeps `config.local.toml`.
  - `"<scratch>/my clone/.venv/bin/csdebug" --help` works.

  Delete the scratch clone afterwards.
- [ ] **Step 6: Stage.** `git add -- install.py tests/test_install.py`

### Task 3: CI, README and install comments

**Files:**
- Modify: `.github/workflows/ci.yml` (`checks` job)
- Modify: `tests/test_ci_workflow.py`
- Modify: `README.md` ("Setup" and "Tests")
- Modify: `pyproject.toml` (top comment) and `requirements-dev.txt` (the `# Install:` comment lines)

**Interfaces:**
- Consumes: `install.py` from Task 2.

- [ ] **Step 1: Write the failing test.** In `tests/test_ci_workflow.py`, add
  `test_ci_runs_install_twice_from_elsewhere`. It checks that the `checks` job's text contains
  `python "$GITHUB_WORKSPACE/install.py"` at least twice and a `cd /` before the first one.
- [ ] **Step 2: Run it and watch it fail.** Run `.venv/bin/python -m pytest -q tests/test_ci_workflow.py`.
  Expected: FAIL.
- [ ] **Step 3: Add the CI step.** In the `checks` job, after `actions/setup-python`, add the step
  `install.py from another folder, twice`, running `cd / && python "$GITHUB_WORKSPACE/install.py" && python "$GITHUB_WORKSPACE/install.py"`.
  Keep the existing pip steps, because `test_ci_runs_lint_tests_scrub` still asserts them and the later steps use
  that Python.
- [ ] **Step 4: Update the README's "Setup" section.**
  - The two commands.
  - One paragraph on what `install.py` does and that it is safe to rerun.
  - A "macOS" line: development only (fast tests, hooks, `csdebug cases` with `brew install llvm@20`); `sweep` needs
    the CVMFS stack.
  - Keep the Windows `pre-commit` note.

  In "What it needs", say macOS works for development. Point the install comments in `pyproject.toml` and
  `requirements-dev.txt` to `install.py`.
- [ ] **Step 5: Verify.** Run `.venv/bin/python -m pytest -q -m "not stack"`, `ruff check .`, `ruff format --check .`
  and `git ls-files -z | xargs -0 .venv/bin/csdebug scrub`. Expected: all pass.
- [ ] **Step 6: Stage.** `git add -- .github/workflows/ci.yml tests/test_ci_workflow.py README.md pyproject.toml requirements-dev.txt`
