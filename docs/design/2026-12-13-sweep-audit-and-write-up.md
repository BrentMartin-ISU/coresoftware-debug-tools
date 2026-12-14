# Sweep audit and write-up Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One audit file per package holding a verdict on each analyzer hit, a per-package done-check, and a
generated write-up (`docs/sweep/write-up.md`) that shows every package's state, its blind spots and every hit with its
path, verdict and reason.

**Architecture:** `tidy/audit.py` reads and matches audit files (pure, plus a `--stub` command that appends empty
entries for unjudged hits) and holds the done-check. `tidy/writeup.py` renders the write-up from the last-run files,
the cases result and the audits (pure `render`, thin `main`). `sweep.py`'s last-run file and `cases.py` gain the few
fields the done-check needs. Nothing rewrites an audit entry: Brent (or Claude, as a marked draft) edits them by hand.

**Tech Stack:** Python 3.12 stdlib (`tomllib`, `json`), pytest, the WSL stack for the real runs.

**Spec:** `docs/superpowers/specs/2026-12-13-analyzer-sweep-v2-design.md` (section 4, "Success, per package",
anti-goals). Builds on plans `2026-12-13-sweep-notes-and-cases.md` and `2026-12-13-sweep-per-package.md` (both staged).

## Global Constraints

- Audit file per package, in dev-tools: `audit/<package path>.toml`, e.g. `audit/offline/packages/trackreco.toml`.
- One entry per hit key: `file`, `check`, `message`, `count`, `verdict` (`real` | `false-alarm` | `unsure`), `reason`
  (one line), `who`, `date`. `message` is the key's message (line numbers normalised to `line N`, as `sweep.key`).
- When the count of a judged key grows: "verdict needs re-check (count N → M)". A new copy is never judged silently.
- Entries that match no hit: "verdict needs re-check". Hits with no verdict are listed. Nothing is dropped silently.
- A verdict is carried over automatically only when file and check match and exactly one candidate exists; it is then
  marked `carried` until Brent confirms it (by editing the entry's `message` to the new one).
- Orphans and re-checks are judged against the checkout's last run.
- Write-up order per package: done-check line, blind spots, then hits: `real` first, then `unsure`, then `false-alarm`.
- 0 hits is never reported as "clean" alone: the package line always shows the blind-spot list beside it.
- Done = 0 built files failed; the cases suite passed on the same stack; every hit has a verdict; blind spots listed.
- Outputs are shareable: repo-relative paths, no private names, no run data. A path outside the checkout under the
  home folder is written with `~` in place of the home folder.
- Never commit (Brent's rule): every task ends with `git add` of its files, not a commit.
- Python: ruff check + ruff format clean; fast tests in seconds, WSL tests marked `slow`.

## Review Focus

1. **Two identical hits, audit count 1** (the same warning twice in one file): shown as "needs re-check (count 1 → 2)",
   never as judged. Test: `test_count_growth_needs_recheck` (Task 2).
2. **An LLVM upgrade rewords a message** (entry's message matches nothing; one hit in the same file and check has no
   verdict): `carried`, not judged, not orphaned; two candidates → no carry, both listed. Tests:
   `test_carried_when_one_candidate`, `test_not_carried_when_two_candidates` (Task 2).
3. **A hand-edited audit file with a typo** (`verdict = "flase-alarm"`, a missing `reason`, a duplicate key, count 0):
   exit 2 naming the file and the entry number, never a traceback, never a silent skip. Test:
   `test_bad_entries_rejected` (Task 2).
4. **A package whose last run predates this plan** (no `failed_built` / `release` in its last-run file): still
   renders; the done-check says why it isn't done ("rerun the sweep") instead of crashing. Test:
   `test_old_last_run_not_done` (Task 3).
5. **A note in a file outside the checkout** (a system header under the WSL home): written with `~`, the home folder
   never in the write-up. Test: `test_home_folder_hidden` (Task 4).

---

### Task 1: The facts the done-check needs

**Files:**
- Modify: `tidy/sweep.py` (`_write_last_run`), `tidy/cases.py` (`run`)
- Test: `tests/test_sweep.py`, `tests/test_cases.py`

**Interfaces:**
- Produces: last-run file keys `"failed_built": list[str]` (errors from the built files' run) and `"release": str`
  (`stack.release()`), beside the existing keys; still `"version": 1`.
- Produces: `cases.result_path() -> Path` = `build_folder() / "result.json"`, written by every `cases.run()`:
  `{"version": 1, "release": str, "finished": ISO UTC str, "ok": bool, "failed": list[str]}` (`failed`: case names
  whose result differs from expected).

- [ ] **Step 1: Write the failing tests**
  - `test_last_run_records_built_failures_and_release` (test_sweep.py): with the `package()` helper, `A.cc` gives an
    error in `pkg/A.cc`, not-built `Dead.cc` an error in `other/H.h`; monkeypatch `sweep.stack.release` (import
    `stack` in sweep if needed) → `"ana.590"`. After `main([... "--package", "pkg"])`, the last-run JSON has
    `failed_built == ["pkg/A.cc"]`, `failed == ["other/H.h", "pkg/A.cc"]`, `release == "ana.590"`.
  - `test_run_writes_result` (test_cases.py): with `analyze` patched to give one expected hit set where one case
    differs, `cases.run()` returns 1 and `result_path()` holds `ok == False`, `failed == [<that case>]` and the patched
    release. Patch `build_folder` to `tmp_path` (the out_dir rule from plan 2: no test writes under the real home).
- [ ] **Step 2: Run them, watch both fail** — `.venv/Scripts/python -m pytest -q tests/test_sweep.py tests/test_cases.py -k "release or result"` → 2 failed (KeyError / missing file).
- [ ] **Step 3: Implement.** `_write_last_run` gains `failed_built: set[str]` and `release: str` parameters; `run()`
  passes the set it already computes and `stack.release()`. `cases.run()` writes the result with `sweep._write`
  (or the same OSError→RuntimeError pattern) after judging.
- [ ] **Step 4: Run the two files** → all pass.
- [ ] **Step 5: Stage** `tidy/sweep.py tidy/cases.py tests/test_sweep.py tests/test_cases.py`.

### Task 2: Audit files: read, match, stub

**Files:**
- Create: `tidy/audit.py`, `audit/README.md` (the format, 15 lines at most, copied from the Global Constraints)
- Test: `tests/test_audit.py`

**Interfaces:**
- Consumes: `sweep.Key`, `sweep.LINE_NUMBER`.
- Produces:
  - `VERDICTS = ("real", "false-alarm", "unsure")`; `DRAFT = "Claude (draft)"` (a `who` that marks a draft verdict).
  - `class Entry(NamedTuple): file: str; check: str; message: str; count: int; verdict: str; reason: str; who: str; date: str`
    with `key` property → `Key`.
  - `audit_path(package: str) -> Path` = `<dev-tools>/audit/<package>.toml`.
  - `load(path: Path) -> list[Entry]`: `[]` when the file is missing; `RuntimeError(f"{path}: entry {i}: {why}")`
    for a bad entry. An entry is `[[hit]]`. Stub entries have `verdict = ""` (not judged yet) and are valid.
  - `class Match(NamedTuple): judged: dict[Key, Entry]; recheck: dict[Key, tuple[Entry, int]]; unjudged: Counter[Key]; drafts: dict[Key, Entry]; carried: dict[Key, Entry]; orphans: list[Entry]`
  - `match(entries: list[Entry], hits: Counter[Key]) -> Match`
  - `stub_text(items: Iterable[tuple[Key, int]], today: str) -> str`: one `[[hit]]` block per (key, copies), with
    `count` = copies, `verdict = ""`, `reason = ""`, `who = ""`, `date = today`. Strings written with `json.dumps`
    (a valid TOML basic string).
  - CLI `python tidy/audit.py --stub <package>` (run in the coresoftware checkout, in WSL): appends a stub for every
    key of the package's last run that has no entry; prints how many; existing text is never rewritten.

- [ ] **Step 1: Write the failing tests** (`k = ("p/A.cc", "clang-analyzer-core.NullDereference", "m")`,
  `e(...)` builds an `Entry` with defaults):
  - `test_judged_when_count_covers`: entry count 2, hits `{k: 2}` → `judged == {k: entry}`, all else empty.
  - `test_count_growth_needs_recheck`: entry count 1, hits `{k: 2}` → `recheck == {k: (entry, 2)}`, not judged.
  - `test_unjudged_and_stub_verdict`: no entry → `unjudged == {k: 1}`; an entry with `verdict = ""` → also unjudged.
  - `test_draft_is_not_judged`: `who = DRAFT` → `drafts == {k: entry}`.
  - `test_orphan_listed`: entry for a key with no hit and no candidate → `orphans == [entry]`.
  - `test_carried_when_one_candidate`: entry `(p/A.cc, check, "old")`, hits `{(p/A.cc, check, "new"): 1}` →
    `carried == {new key: entry}`, no orphan, nothing unjudged.
  - `test_not_carried_when_two_candidates`: two unjudged hits in the same file and check → no carry; entry orphaned,
    both unjudged.
  - `test_bad_entries_rejected` (parametrised over: verdict `"flase-alarm"`; missing `reason`; count `0`; count
    `true`; two entries with one key): `load` raises `RuntimeError` matching `entry 2` (the bad one is second) and the
    file name.
  - `test_stub_round_trips`: `load` of a file written with `stub_text(Counter({k: 3}).items(), "2026-12-13")` gives
    one entry with count 3, `verdict == ""`; a message holding `"` and `\` survives.
  - `test_stub_cli_appends_only_missing` (uses `tmp_path`, patches `audit_path` and `sweep.baseline_path`/`last_run`
    to tmp): a last run with keys k1, k2 and an audit holding k1 → after `main(["--stub", "pkg"])` the file starts
    with its old text byte for byte and has one new block, for k2.
- [ ] **Step 2: Run, watch them fail** — `pytest -q tests/test_audit.py` → collection error (no module `audit`).
- [ ] **Step 3: Implement `tidy/audit.py`.** Matching order: build `judged`/`recheck`/`drafts`/stub-unjudged from
  entries whose key has hits; remaining entries are orphan candidates; for each, the candidates are unjudged keys
  with the same file and check; carry when exactly one candidate and that candidate is claimed by exactly one orphan.
  Keys with hits and no entry are `unjudged` with their count.
- [ ] **Step 4: Run** `pytest -q tests/test_audit.py` → all pass; ruff clean.
- [ ] **Step 5: Stage** `tidy/audit.py audit/README.md tests/test_audit.py`.

### Task 3: Done-check, and `--list-packages` shows it

**Files:**
- Modify: `tidy/audit.py`, `tidy/sweep.py` (`status`)
- Test: `tests/test_audit.py`, `tests/test_sweep.py`

**Interfaces:**
- Consumes: Task 1's last-run keys and `cases.result_path()`; Task 2's `Match`, `match`, `load`, `audit_path`.
- Produces: `audit.hits(run: dict) -> Counter[Key]` (the last-run hits as keys; `status` uses it too) and
  `audit.done_reasons(run: dict, cases_result: dict | None, m: Match) -> list[str]`, empty = done. Reasons, in order:
  - `"rerun the sweep: its last run predates the done-check"` when `failed_built` or `release` is missing;
  - `f"{n} built files failed to compile"`;
  - `"cases never run"` / `f"cases failed: {', '.join(names)}"` / `f"cases ran on {a}, the sweep on {b}"`;
  - `f"{n} hits without a verdict"` (unjudged + recheck + carried + drafts, counted in copies);
  - `f"{n} verdicts match no hit"`.
- `sweep.status()` appends `, {n} without verdict, done` or `, not done: {first reason}`.

- [ ] **Step 1: Write the failing tests**
  - `test_done_when_everything_holds`: run with `failed_built: []`, `release: "r"`, hits judged; cases
    `{"ok": True, "release": "r", "failed": []}` → `[]`.
  - `test_old_last_run_not_done`: run without `failed_built` → first reason starts `"rerun the sweep"`; no exception.
  - `test_each_reason` (parametrised: a built failure; cases `None`; cases failed; release mismatch; one unjudged
    hit; one orphan) → that reason's exact text is in the list.
  - `test_list_packages_shows_done` (test_sweep.py, the plan-2 `listing` helper): a package with a complete last run,
    a passing cases result and a full audit → its line ends `, 0 without verdict, done`; one unjudged → ends
    `, not done: 1 hits without a verdict`.
- [ ] **Step 2: Run, watch them fail** → AttributeError / assertion on the line ending.
- [ ] **Step 3: Implement** `hits`, `done_reasons`; `status` loads the audit and the cases result (an unreadable one
  → its existing "unreadable" style message, no traceback).
- [ ] **Step 4: Run** `pytest -q tests/test_audit.py tests/test_sweep.py` → all pass.
- [ ] **Step 5: Stage** the four files.

### Task 4: The write-up

**Files:**
- Create: `tidy/writeup.py`
- Test: `tests/test_writeup.py`

**Interfaces:**
- Consumes: `audit.load/match/hits/done_reasons/audit_path`, `cases.load_expected`, `cases.result_path`,
  `sweep.packages`, `sweep.baseline_path`, `sweep.last_run`.
- Produces: `render(packages: list[tuple[str, dict | None, list[Entry]]], cases_result: dict | None, blind: list[tuple[str, str]], home: str) -> str`
  (pure; `None` = never run) and `main(argv) -> int` with `[--out PATH]`, default `<dev-tools>/docs/sweep/write-up.md`,
  run in the coresoftware checkout in WSL. Exit 2 with the message on RuntimeError, as `sweep.main`.

Layout of the write-up (Markdown):
1. `# clang-analyzer sweep` and one line: the cases result (`cases: ok on <release>, <finished>` or why not).
2. `## Blind spots`: a table, case and reason, from `expected.toml` entries with `flagged = false`.
3. `## Packages`: a table, one row per package that has a last run: package, files, built failures, not built, hits,
   real, unsure, false-alarm, without verdict, `done` / `not done`. Then one line: `N packages never run`.
4. Per package with a last run, `## <package>`: the done line (`done` or each reason), `blind spots: see above
   (N cases)`, `not built:` list, failures list, then hits grouped under `### needs a verdict` (unjudged, re-check
   with `count N → M`, `carried (was: <old message>)`, drafts with their draft verdict), `### real`, `### unsure`,
   `### false-alarm`. A hit: `` `file:line:col` `` check, message; reason, who, date; then its paths as
   `sweep.note_lines` prints them (in a code block). Then `### verdicts that match no hit`.

- [ ] **Step 1: Write the failing tests** (build `run` dicts by hand; `home="/home/u"`):
  - `test_order_real_unsure_false_alarm`: three judged hits → section headings in that order, each hit under its own.
  - `test_needs_verdict_section`: an unjudged, a re-check (`count 1 → 2`), a carried (`was: old`) and a draft all
    appear under `### needs a verdict`.
  - `test_zero_hits_not_clean`: a package with 0 hits → its row and section show the blind-spot count; the word
    `clean` appears nowhere in the output.
  - `test_never_run_counted`: two packages `None` → `2 packages never run`.
  - `test_home_folder_hidden`: a note path `/home/u/x/y.h` → `~/x/y.h` in the output; `/home/u` absent.
  - `test_orphans_listed`: an orphan entry appears under `### verdicts that match no hit`.
- [ ] **Step 2: Run, watch them fail** → no module `writeup`.
- [ ] **Step 3: Implement** `render` and `main` (`main` builds the list from `sweep.packages(repo)`, reading each
  last run with the same error handling as `status`; an unreadable one is a row saying so, never a traceback).
- [ ] **Step 4: Run** `pytest -q tests/test_writeup.py` → all pass; full fast suite green.
- [ ] **Step 5: Stage** `tidy/writeup.py tests/test_writeup.py`.

### Task 5: VS Code tasks, docs, first real write-up

**Files:**
- Modify: `vscode/tasks.json`, `tests/test_vscode_tasks.py`, `docs/how-it-works/tidy.md`, `README.md`
- Create (generated): `docs/sweep/write-up.md`

**Interfaces:**
- Consumes: the CLIs of Tasks 2 and 4.

- [ ] **Step 1: Write the failing test**: `test_vscode_tasks.py` expects two more labels, `"sweep audit stubs"`
  (prompts for the package, the `sweepPackage` input) and `"sweep write-up"`; run → fails on the label list.
- [ ] **Step 2: Add the two tasks** (same WSL pattern as `"clang-analyzer sweep package"`); run → passes.
- [ ] **Step 3: Docs**: in `docs/how-it-works/tidy.md`, a section `### Audit and write-up`: the audit format (link
  `audit/README.md`), the matching states (judged, re-check, carried, draft, orphan), the done-check reasons, the
  write-up layout, the commands. One README line per new command.
- [ ] **Step 4: Real run (WSL, in the coresoftware checkout)**: `python3 tidy/cases.py` (writes the result), then
  `python3 tidy/writeup.py`. Expected: exit 0; `docs/sweep/write-up.md` lists KFP, trackreco and g4detectors with a
  last run, every other package counted as never run, each run package `not done` (no audit yet), and no `/home/`
  in the file (`grep -c /home/ docs/sweep/write-up.md` → 0). If trackreco's or KFP's last run predates Task 1, its
  reason is "rerun the sweep": rerun those two packages first (about 8 minutes), then the write-up again.
- [ ] **Step 5: First drafts (KFP)**: `python3 tidy/audit.py --stub offline/packages/KFParticle_sPHENIX`, then fill
  the two entries as drafts (`who = "Claude (draft)"`): candidateSelection's null `track` → `false-alarm` (a null map
  entry is impossible: the 2026-12-13 investigation), Container's virtual call in the destructor → the verdict the
  code supports, one line why. Rerun the write-up: KFP shows both under `needs a verdict` as drafts. Brent confirms
  by setting `who` and `date`.
- [ ] **Step 6: Stage** the task's files, `audit/offline/packages/KFParticle_sPHENIX.toml` and
  `docs/sweep/write-up.md`; run the full fast suite (`pytest -q -m "not slow"`) → green.

---

## Self-review notes

- Spec 4 coverage: audit file and fields (Task 2), count growth (Task 2), write-up generator, its order and sources
  (Task 4), orphans and unjudged (Tasks 2, 4), carry with `carried` (Task 2), done-check (Task 3), `--list-packages`
  verdicts missing and done (Task 3, spec 3's last bullet). Drafts by Claude (spec: "asks Claude to draft them for
  his review"): Task 2's `DRAFT`, Task 5 step 5.
- Calls made here (Claude's): drafts are marked by `who = "Claude (draft)"` and never count as judged; `carried` is
  computed when matching, never written into the audit; the cases result file and the last-run `release` /
  `failed_built` fields exist so "passed on the same stack" and "0 built files failed" can be checked; the write-up is
  generated into the repo as the spec says, so it goes stale until regenerated (its per-package run dates show it).
