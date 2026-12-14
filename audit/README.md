# Audit files: a verdict on each analyzer hit

One file per coresoftware package, `audit/<package path>.toml` (e.g. `audit/offline/packages/trackreco.toml`), one
`[[hit]]` entry per hit key of the package's sweep:

```toml
[[hit]]
file = "offline/packages/trackreco/PHActsTrkFitter.cc"
check = "clang-analyzer-core.NullDereference"
message = "Called C++ object pointer is null"   # line numbers written as "line N", as the sweep keys them
count = 1              # how many identical hits this verdict covers; more in a run = "needs re-check (count N → M)"
verdict = "false-alarm"  # real | false-alarm | unsure ("" = not judged yet)
reason = "one line: why"
who = "Brent"          # "Claude (draft)" = a draft for Brent's review, not yet a verdict
date = "2026-12-13"
# source = "static"    # which source found it (csdebug/finding.py); left out = "static", as in every file so far
```

An entry's key is (source, file, check, message): it matches the findings of the last run with the same key.

`csdebug audit --stub <package>` adds empty entries for the hits of the last run that have none; fill them in by hand.
Nothing rewrites an entry. How entries are matched and shown: `docs/how-it-works/tidy.md`, "Audit and write-up".

Open problems in the tools themselves (not in coresoftware): `audit/known-issues.md`.
