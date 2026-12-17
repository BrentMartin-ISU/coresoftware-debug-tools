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
  `CSDEBUG_ERROR` (exit 1), and the line names the file.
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
- **Input checks:** the list is read by the macro itself; an empty list, a listed file that doesn't exist, or a first
  name not ending in `-<run>-<segment>.<ext>` (digits in both fields) stops the run with `CSDEBUG_ERROR` (exit 1)
  instead of a clean-looking empty run.

## Adding a chain

Make `chains/<name>/` with a `chain.toml` and the macro, and copy both `csdebug` blocks into the macro.

## First run (cluster)

On an sPHENIX node (EL9, CVMFS):

```bash
source /cvmfs/sphenix.sdcc.bnl.gov/alma9.2-gcc-14.2.0/opt/sphenix/core/bin/sphenix_setup.sh -n ana.590
# clone where there is space (not your home folder: builds and runs go into the clone's out/)
git clone <this repository> coresoftware-debug-tools && python3 coresoftware-debug-tools/install.py
source coresoftware-debug-tools/.venv/bin/activate
# edit the values block at the top of coresoftware-debug-tools/chains/kfp/Fun4All_HF.C (absolute paths)
cd <your coresoftware checkout>
csdebug runtime --chain kfp -- 10      # Fun4All_HF.C(10): 10 events of the list in the values block
```

It builds the canary and the chain's packages into `out/<checkout>-<hash>/runtime/ubsan/` in this clone (logs in
`logs/`; `out/` is gitignored), runs the macro in `runtime/runs/<time>/` (its output in `root.log`, UBSan's in `ubsan.*`) and prints:
- the runtime-error count, and whether the canary reported (it must: otherwise the checks were not active);
- for each package, where each of its libraries was loaded from: `ours` is the checked build; `release (...)` means
  the release's copy ran instead, so that package was not checked.

Exit 0: all of that held. 1: it ran but something above did not hold. 2: it could not run (the line says why). Any
host that isn't an EL9 sPHENIX node gets exit 2 and the reason.
