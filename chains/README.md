# Chains

One folder per chain the runtime analyzer runs (`csdebug runtime --chain <name>`). Each holds:

- `chain.toml`: `macro` (the macro to run), `packages` (rebuilt with the runtime checks, in build order) and `source`
  (where the macro came from, so drift can be noticed).
- The macro and the files it includes.

## kfp

`Fun4All_HF.C` and `HF_selections.C`: the KFParticle production chain, from kfpcheck (see `source`).

- **Values:** edit the block at the top of `Fun4All_HF.C` marked `values: edit here`: the streaming-DST list (used
  when no input is passed) and the kappa lookup CSV, both as absolute paths (the macro runs in its own run folder).
  The block also holds the runs the kappa CSV covers (`csdebugKappaFirstRun`, `csdebugKappaLastRun`): change them
  with the CSV. Conditions come from the live CDB.
- **Input:** a list holds one run and one kind of DST. An entry with another run or kind stops the run with
  `CSDEBUG_ERROR` (exit 1), and the line names the file. So does a local entry that can't be opened; `root://`
  (remote) entries go to the input manager unchecked. A list entry that is a local file needs an absolute path too
  (the macro runs in its own folder). A failed `End()` (a nonzero sum of the modules' results) also exits 1, and the
  outputs are not published.
- **Output folder:** keep `outDir` at its default (the run's own folder), or give each run its own: two runs sharing
  one folder overwrite each other's output.
- **Swapping the macro:** replace the file, and keep its two `csdebug` blocks (the canary at the start, the
  `CSDEBUG_RAN` and `CSDEBUG_LIB` lines before the end). Without them a run can't prove its checks were active, and
  every package reads "unknown".

## jets

`Fun4All_CaloJetProductionYear3.C`: calorimeter jets from DST_CALO, copied from the sPHENIX macros repository (see
`source`). It runs `BeamBackgroundFilterAndQA` with the StreakSidebandFilter, the target of this chain: the
presentation's `StreakSidebandFilter.cc:83` bug, an out-of-range read of the tower row below phi bin 0. Only
`jetbackground` is rebuilt.

- **Values:** the block at the top holds the DST_CALO list (absolute path).
- **Run:** `csdebug runtime --chain jets -- 1000` (the first argument is the event count; 0 means all).
- **When the bug fires:** it needs no beam background. The read happens for any good-status tower at phi bin 0 with
  at least `minStreakTwrEne` (0.6 GeV), before the filter decides anything (as in the design, success item 3). A quiet
  input can still have none.
- **p+p or Au+Au:** set `HIJETS::is_pp` to match the input (it is `true` now). That one line switches everything the
  macros repository's p+p macro does differently: `NoBkgdSubJetReco()` instead of `HIJetReco()`, unsubtracted jets
  in the QA (`JetQA::UseBkgdSub`), and no centrality.
- **Input checks:** the list is read by the macro itself; an empty list, a listed local file that doesn't exist or
  can't be opened, or a first name not ending in `-<run>-<segment>.root` (1 to 9 digits in each field, as
  `Fun4AllUtils::GetRunSegment` reads it) stops the run with `CSDEBUG_ERROR` (exit 1) instead of a clean-looking empty
  run. `root://` (remote) entries go to the input manager unchecked. A list entry that is a local file needs an
  absolute path too (the macro runs in its own folder). A failed `End()` also exits 1.

## full

`macros.toml`: not a chain but the table of the full run (`docs/design/2026-12-24-full-run-design.md`): the macros
repository's commit, the runs whose files are used, and one `[[macro]]` entry per macro, run unedited.

- **Add a macro:** a person reads it first, at the pinned commit: what it reads, what it writes and which shell commands
  it runs. The tool's text check for writes outside the job's folder is not a wall.
- Then add an entry; the comment at the top of the file lists its keys. Arguments go by parameter name; the rest keep
  the macro's defaults. A file type needs a production tag in the run (`raw:` types need none).
- A macro that may write outside the job's folder is refused until its arguments point it elsewhere or `reviewed` says
  why it is safe. One that can't run as it is gets only `path` and `skip`.

## Adding a chain

Make `chains/<name>/` with a `chain.toml` and the macro, and copy both `csdebug` blocks into the macro.

To run on the cluster, see the README section [Runtime analyzer (cluster)](../README.md#runtime-analyzer-cluster).
