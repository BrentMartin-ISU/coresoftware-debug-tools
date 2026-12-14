#ifndef FUN4ALL_CALOJETPRODUCTIONYEAR3_C
#define FUN4ALL_CALOJETPRODUCTIONYEAR3_C

#include <GlobalVariables.C>

#include <G4_ActsGeom.C>
#include <G4_Centrality.C>
#include <G4_Global.C>
#include <G4_Magnet.C>
#include <HIJetReco.C>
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
#include <fun4all/Fun4AllUtils.h>

#include <phool/recoConsts.h>

#include <TClassEdit.h>  // csdebug: module class names
#include <TSystem.h>

#include <cstdlib>
#include <fstream>
#include <iostream>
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

  // qa options
  JetQA::DoInclusive      = true;
  JetQA::DoTriggered      = true;
  JetQA::DoPP             = HIJETS::is_pp;
  JetQA::UseBkgdSub       = true;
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

  // grab 1st file from input lists
  std::ifstream files(inlist);
  std::string first;
  std::getline(files, first);
  if (first.empty())
  {
    // csdebug: no input is a failure, not an empty run that looks clean
    std::cout << "CSDEBUG_ERROR no input in \"" << inlist << "\": pass a .list or set csdebugInputList" << std::endl;
    gSystem->Exit(1);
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
  indst->AddListFile(inlist);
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

  // do jet reconstruction
  HIJetReco();  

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
  se->run(nEvents);
  se->End();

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
  gSystem->Exit(0);

}

#endif

// end ------------------------------------------------------------------------
