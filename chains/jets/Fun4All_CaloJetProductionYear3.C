#ifndef FUN4ALL_CALOJETPRODUCTIONYEAR3_C
#define FUN4ALL_CALOJETPRODUCTIONYEAR3_C

#include <GlobalVariables.C>

#include <G4_ActsGeom.C>
#include <G4_Centrality.C>
#include <G4_Global.C>
#include <G4_Magnet.C>
#include <HIJetReco.C>
#include <NoBkgdSubJetReco.C>  // csdebug: p+p, as the macros repository's p+p jet macro
#include <Jet_QA.C>
#include <QA.C>
#include <Trkr_Reco.C>
#include <Trkr_RecoInit.C>
#include <Trkr_TpcReadoutInit.C>
#include <Calo_Calib.C>  // csdebug: DST_CALOFITTING input has no calibrated towers

#include <g4centrality/PHG4CentralityReco.h>

#include <globalvertex/GlobalVertexReco.h>

#include <jetbackground/BeamBackgroundFilterAndQA.h>

#include <mbd/MbdReco.h>

#include <zdcinfo/ZdcReco.h>

#include <qautils/QAHistManagerDef.h>

#include <ffamodules/CDBInterface.h>
#include <ffamodules/FlagHandler.h>

#include <fun4all/Fun4AllDstInputManager.h>
#include <fun4all/Fun4AllDstOutputManager.h>
#include <fun4all/Fun4AllInputManager.h>
#include <fun4all/Fun4AllRunNodeInputManager.h>
#include <fun4all/Fun4AllServer.h>
#include <fun4all/Fun4AllSyncManager.h>  // csdebug: tells an aborted run from used-up input
#include <fun4all/Fun4AllUtils.h>

#include <phool/recoConsts.h>

#include <TClassEdit.h>  // csdebug: module class names
#include <TFile.h>       // csdebug: opens a listed file once, to know it is readable
#include <TSystem.h>

#include <cstdlib>
#include <fstream>
#include <iostream>
#include <memory>
#include <set>
#include <typeinfo>
#include <optional>
#include <string>
#include <utility>
#include <vector>

// load libraries
R__LOAD_LIBRARY(libcentrality.so)
R__LOAD_LIBRARY(libg4centrality.so)
R__LOAD_LIBRARY(libglobalvertex.so)
R__LOAD_LIBRARY(libfun4all.so)
R__LOAD_LIBRARY(libffamodules.so)
R__LOAD_LIBRARY(libjetbackground.so)
R__LOAD_LIBRARY(libjetqa.so)
R__LOAD_LIBRARY(libmbd.so)
R__LOAD_LIBRARY(libqautils.so)
R__LOAD_LIBRARY(libzdcinfo.so)



// ---- values: edit here (csdebug runtime analyzer) ----
// Absolute paths: the macro runs in its own run folder, so a relative path would not be found.
// The input when none is passed to the macro: a .list of DST_CALO files (one per line).
const std::string csdebugInputList = "/sphenix/user/bmartin/tests/runtime_79513/run79513_calofitting_seg00000.list";  // run 79513 seg 0, DST_CALOFITTING pro001_pcdb001_v001 (p+p, no DST_CALO for this run)
// ---- end of values ----

// ============================================================================
//! Calorimeter jet production macro for year 3 (AuAu)
// ============================================================================
/*! Jet production macro for AuAu-running in year 3. Currently used for
 *  producing for QA. Can be adapted for production of JET DSTs in the
 *  future.
 *
 *  Necessary inputs for calo jets:
 *    - DST_CALO
 */
void Fun4All_CaloJetProductionYear3(
  const int nEvents = 0,
  const std::string& inlistArg = "",  // csdebug: empty = csdebugInputList above
  const std::string& outfile = "DST_JET-00053877-0000.root",
  const std::string& outfile_hist = "HIST_JETQA-00053877-0000.year2aa_tracktest.root",
  const std::string& dbtag = "newcdbtag"
) {

  // ---- csdebug: load the canary first; its runtime error proves the checks are active in this run ----
  if (const char *canary = gSystem->Getenv("CSDEBUG_CANARY")) gSystem->Load(canary);
  const std::string inlist = inlistArg.empty() ? csdebugInputList : inlistArg;
  // ---- end csdebug ----

  // set options --------------------------------------------------------------

  // turn on/off DST output and/or QA
  Enable::DSTOUT           = false;
  Enable::QA               = true;
  Enable::HIJETS_VERBOSITY = 0;
  Enable::JETQA_VERBOSITY  = std::max(Enable::VERBOSITY, Enable::HIJETS_VERBOSITY);

  // jet reco options
  Enable::HIJETS         = true;
  Enable::HIJETS_TOWER   = true;
  Enable::HIJETS_TRACK   = false;
  Enable::HIJETS_PFLOW   = false;
  HIJETS::is_pp          = true;  // csdebug: run 79513 is p+p
  HIJETS::do_vertex_type = true;
  HIJETS::vertex_type    = Enable::HIJETS_TRACK ? GlobalVertex::SVTX : GlobalVertex::MBD;

  // csdebug: p+p jets as in the macros repository's p+p macro (Fun4All_CaloJetProductionYear2.C)
  Enable::NSJETS         = HIJETS::is_pp;
  Enable::NSJETS_TOWER   = Enable::HIJETS_TOWER;
  Enable::NSJETS_TRACK   = Enable::HIJETS_TRACK;
  Enable::NSJETS_PFLOW   = Enable::HIJETS_PFLOW;
  NSJETS::is_pp          = HIJETS::is_pp;
  NSJETS::do_vertex_type = HIJETS::do_vertex_type;
  NSJETS::vertex_type    = HIJETS::vertex_type;

  // qa options
  JetQA::DoInclusive      = true;
  JetQA::DoTriggered      = true;
  JetQA::DoPP             = HIJETS::is_pp;
  JetQA::UseBkgdSub       = !HIJETS::is_pp;  // csdebug: p+p has no background subtraction
  JetQA::RestrictPtToTrig = false;
  JetQA::RestrictEtaByR   = true;
  JetQA::HasTracks        = Enable::HIJETS_TRACK || Enable::HIJETS_PFLOW;
  JetQA::HasCalos         = Enable::HIJETS_TOWER || Enable::HIJETS_PFLOW;

  // tracking options
  G4TPC::ENABLE_MODULE_EDGE_CORRECTIONS = true;
  Enable::MVTX_APPLYMISALIGNMENT        = true;
  ACTSGEOM::mvtx_applymisalignment      = Enable::MVTX_APPLYMISALIGNMENT;
  TRACKING::streaming_mode                     = HIJETS::is_pp;

  // initialize interfaces, register inputs -----------------------------------

  // initialize F4A server
  Fun4AllServer* se = Fun4AllServer::instance();
  se->Verbosity(1);

  // csdebug: read the list here (AddListFile drops a last line without a newline), and fail on anything that would
  // otherwise give an empty run that looks clean: no entries, a missing or unreadable file, a name without -<run>-<segment>.
  std::ifstream files(inlist);
  std::vector<std::string> dstFiles;
  for (std::string line; std::getline(files, line);)
  {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line.empty() || line[0] == '#') continue;
    if (line.find("://") == std::string::npos && gSystem->AccessPathName(line.c_str()))
    {
      std::cout << "CSDEBUG_ERROR listed file not found: " << line << std::endl;
      gSystem->Exit(1);
    }
    if (line.find("://") == std::string::npos)
    {
      // csdebug: Fun4All skips a file it can't open during the run, so open it now with ROOT (not an input manager,
      // whose fileopen reads into the server's tree)
      std::unique_ptr<TFile> probe(TFile::Open(line.c_str(), "READ"));
      const bool readable = probe && !probe->IsZombie();
      if (!readable)
      {
        std::cout << "CSDEBUG_ERROR listed file cannot be opened: " << line << std::endl;
        gSystem->Exit(1);
      }
    }
    dstFiles.push_back(line);
  }
  if (dstFiles.empty())
  {
    std::cout << "CSDEBUG_ERROR no input in \"" << inlist << "\": pass a .list or set csdebugInputList" << std::endl;
    gSystem->Exit(1);
  }
  const std::string first = dstFiles.front();
  {
    // csdebug: the name ends in -<run>-<segment>.root, as Fun4AllUtils::GetRunSegment reads it: the extension is exactly
    // .root, and the run and segment fields hold 1 to 9 digits (more would not fit an int)
    const std::string base = first.substr(first.find_last_of('/') + 1);
    const auto dot = base.rfind('.');
    const std::string stem = dot == std::string::npos ? std::string() : base.substr(0, dot);
    const auto dash2 = stem.rfind('-');
    const auto dash1 = dash2 == std::string::npos || dash2 == 0 ? std::string::npos : stem.rfind('-', dash2 - 1);
    bool nameOk = dot != std::string::npos && base.substr(dot) == ".root" && dash1 != std::string::npos;
    if (nameOk)
    {
      const std::string run = stem.substr(dash1 + 1, dash2 - dash1 - 1);
      const std::string segment = stem.substr(dash2 + 1);
      nameOk = !run.empty() && run.size() <= 9 && run.find_first_not_of("0123456789") == std::string::npos
            && !segment.empty() && segment.size() <= 9 && segment.find_first_not_of("0123456789") == std::string::npos;
    }
    if (!nameOk)
    {
      std::cout << "CSDEBUG_ERROR no -<run>-<segment>.root (1 to 9 digits in each field) in the first input's name: " << first << std::endl;
      gSystem->Exit(1);
    }
  }

  // grab run and segment no.s
  std::pair<int, int> runseg = Fun4AllUtils::GetRunSegment(first);
  int runnumber = runseg.first;

  // set up reconstruction constants, DB tag, timestamp
  recoConsts* rc = recoConsts::instance();
  rc->set_StringFlag("CDB_GLOBALTAG", dbtag);
  rc->set_uint64Flag("TIMESTAMP", runnumber);

  // connect to conditions database
  CDBInterface* cdb = CDBInterface::instance();
  cdb->Verbosity(1);

  // set up flag handler
  FlagHandler* flag = new FlagHandler();
  se->registerSubsystem(flag);

  // read in input
  Fun4AllInputManager* indst = new Fun4AllDstInputManager("indst");
  for (const auto& dst : dstFiles) indst->AddFile(dst);  // csdebug: the list read above
  se->registerInputManager(indst);

  // set up tracking
  if (JetQA::HasTracks)
  {
    // register tracking geometry
    Fun4AllRunNodeInputManager* ingeom = new Fun4AllRunNodeInputManager("ingeom");
    ingeom->AddFile(cdb->getUrl("Tracking_Geometry"));
    se->registerInputManager(ingeom);

    // initialize tracking
    TpcReadoutInit(runnumber);
    TrackingInit();
  }

  // register reconstruction modules ------------------------------------------

  // csdebug: DST_CALOFITTING input: calibrate the towers and reconstruct the MBD vertex from the raw container
  Process_Calo_Calib();
  MbdReco* mbdreco = new MbdReco();
  se->registerSubsystem(mbdreco);

  // do vertex & centrality reconstruction
  Global_Reco();
  if (!HIJETS::is_pp)
  {
    Centrality();
  }

  // filter out beam-background events (use default parameters for
  // streak-sideband filter)
  BeamBackgroundFilterAndQA* filter = new BeamBackgroundFilterAndQA("BeamBackgroundFilterAndQA");
  filter->Verbosity(std::max(Enable::QA_VERBOSITY, Enable::JETQA_VERBOSITY));
  filter->SetConfig(
    {
      .debug          = false,
      .doQA           = Enable::QA,
      .doEvtAbort     = false,
      .filtersToApply = {"StreakSideband"}
    }
  );
  se->registerSubsystem(filter);

  // do jet reconstruction (csdebug: p+p without background subtraction)
  if (HIJETS::is_pp)
  {
    NoBkgdSubJetReco();
  }
  else
  {
    HIJetReco();
  }

  // register modules necessary for QA
  if (Enable::QA)
  {
    DoRhoCalculation();
    Jet_QA();
  }

  // if needed, save DST output
  if (Enable::DSTOUT)
  {
    Fun4AllDstOutputManager* out = new Fun4AllDstOutputManager("DSTOUT", outfile);
    out->StripNode("CEMCPackets");
    out->StripNode("HCALPackets");
    out->StripNode("ZDCPackets");
    out->StripNode("SEPDPackets");
    out->StripNode("MBDPackets");
    se->registerOutputManager(out);
  }

  // run & exit ---------------------------------------------------------------

  // run4all
  // csdebug: the status alone can't tell an aborted run: Fun4All sums the inputs' return codes, so two inputs ending
  // in the same pass give -2, the value of ABORTRUN. An input that ends closes itself, so a module aborted the run
  // (ABORTRUN or ABORTPROCESSING) when the status is not 0 and every input is still open. Read before End().
  const int csdebugRunStatus = se->run(nEvents);
  bool csdebugAllInputsOpen = true;
  for (const auto* manager : se->getSyncManager()->GetInputManagers())
  {
    if (!manager->IsOpen()) csdebugAllInputsOpen = false;
  }
  const bool csdebugAborted = csdebugRunStatus != 0 && csdebugAllInputsOpen;
  const int csdebugEndStatus = se->End();  // csdebug: the sum of the modules' End() results
  if (csdebugEndStatus != 0) std::cout << "CSDEBUG_ERROR End() returned " << csdebugEndStatus << std::endl;
  const bool csdebugFailed = csdebugAborted || csdebugEndStatus != 0;

  // if needed, save QA output
  if (Enable::QA)
  {
    QAHistManagerDef::saveQARootFile(outfile_hist);
  }

  // print used DB files, time elapsed and delete server
  cdb->Print();
  se->PrintTimer();

  // ---- csdebug: the modules that ran (with their class) and every library loaded; csdebug runtime reads these ----
  for (auto it = se->timer_begin(); it != se->timer_end(); ++it)
  {
    const std::string module = it->first.substr(0, it->first.rfind("_TOP"));
    SubsysReco *reco = se->getSubsysReco(module);
    if (reco && it->second.get_accumulated_time() > 0)
    {
      int err = 0;
      char *cls = TClassEdit::DemangleTypeIdName(typeid(*reco), err);
      std::cout << "CSDEBUG_RAN " << module << " " << (cls ? cls : "?") << std::endl;
      std::free(cls);
    }
  }
  {
    std::ifstream maps("/proc/self/maps");
    std::set<std::string> libs;
    std::string line;
    while (std::getline(maps, line))
    {
      const auto slash = line.find('/');
      if (slash != std::string::npos && line.find(".so", slash) != std::string::npos) libs.insert(line.substr(slash));
    }
    for (const auto &lib : libs) std::cout << "CSDEBUG_LIB " << lib << std::endl;
  }
  // ---- end csdebug ----

  delete se;

  // announce end and exit
  std::cout << "Jets are done!" << std::endl;
  gSystem->Exit(csdebugFailed ? 1 : 0);  // csdebug

}

#endif

// end ------------------------------------------------------------------------
