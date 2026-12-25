#include <fun4all/Fun4AllServer.h>

#include <calotrigger/TriggerRunInfoReco.h>
#include <globalvertex/GlobalVertexReco.h>

#include <TSystem.h>

#include <cfloat>
#include <iostream>

#pragma GCC diagnostic push

#pragma GCC diagnostic ignored "-Wundefined-internal"

#include <kfparticle_sphenix/KFParticle_sPHENIX.h>

#pragma GCC diagnostic pop

R__LOAD_LIBRARY(libkfparticle_sphenix.so)
R__LOAD_LIBRARY(libcalotrigger.so)
// kfp_check: libkfparticleqa removed (no QA module is registered, and ana.590's build of it is linked against ana.590's KFP)

// ============================================================================================================
// Local vs server KFParticle build check: every channel runs a DIFFERENT configuration, so that between them
// the run exercises as many KFParticle code paths as possible. Each channel keeps the cuts it had before
// (HF_selections.C.sharedSettings), which are known to give candidates; what changes per channel is mostly
// which options are switched on, and any cut added here is set loose enough to keep candidates.
//
//   channel   mother     what this channel exercises
//   pipi      K_S0       saveDST + track and particle
//                        containers; trigger info; tracks extrapolated to the SV; minimum radial SV and
//                        decay-length significance (3D and XY) cuts
//   ppi       Lambda0    NO primary-vertex constraint; TPC-only tracks; 2D track-vertex matching; zero-mass
//                        tracks not allowed; track-to-track bunch-crossing match instead of track-to-vertex;
//                        no detector / dE/dx / all-PV info; XY decay length, XY DIRA, flight-distance chi2
//   KK        phi        dE/dx PID; best candidate chosen by mass error; lightweight nTuple; global vertex
//                        map instead of the SVTX map; maximum track pT and pT chi2 cuts
//   Lambdapi  Xi-        intermediate Lambda0 with mass constraint, intermediate cuts set as RANGES (incl.
//                        decay length/time, 3D and XY); bunch crossing zero only; saveDST; trigger info
//   Kpi       D0         FAKE primary vertex (no vertex map); PV-dependent cuts opened up accordingly
//   Kpipi     D+         ordered prong combinations; tracks extrapolated to the SV; no dE/dx info; track and
//                        mother PV-DCA significance and XY DCA cuts; decay-time cuts; vertex chi2 cut
//   KKpi      D_s+       intermediate phi WITHOUT mass constraint, open intermediate PV cuts; no detector
//                        info; decay-length significance
//                        (setIntermediateMinPV_DCA* are NOT usable: they leave the maximum vector empty and the
//                         selection reads it, KFParticle_eventReconstruction.cc:471, segfault in both builds)
//   pKpi      Lambda_c+  forced mixed event (tracks from different crossings); vertex-volume and TPOT-hit cuts
//   ee        gamma      calo info and track-EMCal matching (needs get_calo_info); global vertex map; bunch
//                        crossing zero only
// ============================================================================================================

namespace HeavyFlavorReco
{
  int VERBOSITY_HF = 0;

  bool run_pipi_reco = true;
  bool run_ppi_reco = true;
  bool run_KK_reco = true;
  bool run_Lambdapi_reco = true;
  bool run_Kpi_reco = true;
  bool run_Kpipi_reco = true;
  bool run_KKpi_reco = true;
  bool run_pKpi_reco = true;
  bool run_ee_reco = true;

  std::string output_dir = "./"; //Top dir of where the output nTuples will be written
  std::string kfp_header = "outputKFParticle_";
  std::string processing_folder = "inReconstruction/";
  std::string trailer = ".root";

  // Mass windows (GeV), {min, max}
  float KS0_mass[2] = {0.40, 0.60};
  float L0_mass[2] = {1.08, 1.15};
  float Xi_mass[2] = {1.3, 1.35}; //Check mass ranges
  float Xi_L0_intermediate_mass[2] = {1.1057, 1.1257}; //Lambda inside Xi-
  float phi_mass[2] = {0.98, 1.1};
  float Ds_phi_intermediate_mass[2] = {0.99, 1.05}; //phi inside Ds+
  float D0_mass[2] = {1.7, 2.0};
  float Dp_mass[2] = {1.7, 2.0};
  float Ds_mass[2] = {1.7, 2.2};
  float Lc_mass[2] = {2.1, 2.5};
  float ee_mass[2] = {0.0, 0.1};

  // https://wiki.bnl.gov/sPHENIX/index.php/KFParticle
  std::string pipi_decay_descriptor = "K_S0 -> pi^+ pi^-"; //See twiki on how to set this
  std::string pipi_reconstruction_name = "pipi_reco"; //Used for naming output folder, file and node
  std::string pipi_output_reco_file;
  std::string pipi_output_dir;

  std::string ppi_decay_descriptor = "[Lambda0 -> proton^+ pi^-]cc"; //See twiki on how to set this
  std::string ppi_reconstruction_name = "ppi_reco"; //Used for naming output folder, file and node
  std::string ppi_output_reco_file;
  std::string ppi_output_dir;

  std::string KK_decay_descriptor = "phi -> K^+ K^-"; //See twiki on how to set this
  std::string KK_reconstruction_name = "KK_reco"; //Used for naming output folder, file and node
  std::string KK_output_reco_file;
  std::string KK_output_dir;

  std::string Lambdapi_decay_descriptor = "[Xi- -> {Lambda0 -> proton^+ pi^-} pi^-]cc"; //See twiki on how to set this
  std::string Lambdapi_reconstruction_name = "Lambdapi_reco"; //Used for naming output folder, file and node
  std::string Lambdapi_output_reco_file;
  std::string Lambdapi_output_dir;

  std::string Kpi_decay_descriptor = "[D0 -> K^- pi^+]cc"; //See twiki on how to set this
  std::string Kpi_reconstruction_name = "Kpi_reco"; //Used for naming output folder, file and node
  std::string Kpi_output_reco_file;
  std::string Kpi_output_dir;

  std::string Kpipi_decay_descriptor = "[D+ -> K^- pi^+ pi^+]cc"; //See twiki on how to set this
  std::string Kpipi_reconstruction_name = "Kpipi_reco"; //Used for naming output folder, file and node
  std::string Kpipi_output_reco_file;
  std::string Kpipi_output_dir;

  std::string KKpi_decay_descriptor = "[D_s+ -> {phi -> K^+ K^-} pi^+]cc"; //phi as an intermediate state
  std::string KKpi_reconstruction_name = "KKpi_reco"; //Used for naming output folder, file and node
  std::string KKpi_output_reco_file;
  std::string KKpi_output_dir;

  std::string pKpi_decay_descriptor = "[Lambda_c+ -> proton^+ K^- pi^+]cc"; //See twiki on how to set this
  std::string pKpi_reconstruction_name = "pKpi_reco"; //Used for naming output folder, file and node
  std::string pKpi_output_reco_file;
  std::string pKpi_output_dir;

  std::string ee_decay_descriptor = "[gamma -> e^+ e^-]cc"; //See twiki on how to set this
  std::string ee_reconstruction_name = "ee_reco"; //Used for naming output folder, file and node
  std::string ee_output_reco_file;
  std::string ee_output_dir;

  bool doRescale = true;
  std::string momReweightTrackMap = "SvtxTrackMapMomentumScaleCorrected";
  bool save_kfpntuple = true;
  bool use_pid = false;
  bool save_tracks_to_DST = false;
  bool dont_use_global_vertex = true;
  bool require_track_and_vertex_match = true;
  bool save_all_vtx_info = true;
  bool constrain_phi_mass = true;
  bool use_2D_matching = false;
  bool get_trigger_info = true;   // registers TriggerRunInfoReco; pipi and Lambdapi write the trigger branches
  bool get_detector_info = true;
  bool get_dEdx_info = true;
  bool get_calo_info = false;     // kfp_check: off, no calo DST locally (was true: loads the calo DST and runs calo reco; ee writes the calo branches)
  float pid_frac = 0.4;
  float cemc_proj_radius = 102.9; //Virgile recommendation according to DetailedCalorimeterGeometry
  bool constrain_lambda_mass = true;
  bool extrapolate_tracks_to_secondary_vertex = false; // Set to false to ensure the pT map is accurate for asymmetry study

  //Unused: values that switch a cut off, shared by every channel.
  float unused_cuts_setMotherPV_DCA{FLT_MAX};
  float unused_cuts_setMotherPV_DCA_XY{FLT_MAX};
  float unused_cuts_setMotherPV_DCA_StdDev{FLT_MAX};
  float unused_cuts_setFlightDistancechi2{-1.};
  float unused_cuts_setMinDIRA{-1.1};
  float unused_cuts_setMinDIRA_XY{-1.1};
  float unused_cuts_setDecayLengthRange_max{FLT_MAX};
  float unused_cuts_setDecayLengthRange_XY_min{-10.};
  float unused_cuts_setDecayLengthRange_XY_max{FLT_MAX};
  float unused_cuts_setDecayTimeRange_XY_min{-10000};
  float unused_cuts_setDecayTimeRange_XY_max{FLT_MAX};
  float unused_cuts_setDecayTimeRange_min{-10000};
  float unused_cuts_setDecayTimeRange_max{FLT_MAX};
  float unused_cuts_setMinDecayTimeSignificance{-1e5};
  float unused_cuts_setMinDecayLengthSignificance{-1e5};
  float unused_cuts_setMinDecayLengthSignificance_XY{-1e5};
  float unused_cuts_setMinimumTrackPT{0.0};
  float unused_cuts_setMinimumTrackPV_DCA{-1.};
  float unused_cuts_setMinimumTrackPV_DCA_StdDev{-1.};
  float unused_cuts_setMinimumTrackPV_DCA_StdDev_XY{-1.};
  float unused_cuts_setMaximumTrackPTchi2{FLT_MAX};
  float unused_cuts_setMaximumTrackchi2nDOF{400.};
  float unused_cuts_setMaximumDaughterDCA_XY{1};
  float unused_cuts_setMotherPT{0};
  float unused_cuts_setMaximumMotherVertexVolume{0.1};

  //Light flavor (K_S0, Lambda, Xi) used
  float lf_cuts_setMinDIRA{0.95};
  float lf_cuts_setDecayLengthRange_min{0.5};
  float lf_cuts_setMinimumTrackPV_DCA_XY{0.05};
  int lf_cuts_setMinMVTXhits{0};
  int lf_cuts_setMinINTThits{0};
  int lf_cuts_setMinTPChits{25};
  float lf_cuts_setMaximumVertexchi2nDOF{FLT_MAX}; // also used by phi (KK)
  float lf_cuts_setMaximumDaughterDCA{0.1};

  //Heavy flavor used (D0, D+, Ds+, Lambda_c+)
  float hf_track_to_track_DCA = 0.05;
  float hf_mother_PV_DCA = 0.02;
  float hf_daughter_PV_DCA = 0.005;
  float hf_daughter_PV_DCA_XY = 0.005;
  float hf_min_flight_distance = 0.006;
  float hf_max_flight_distance = 0.12;
  float hf_min_dira = 0.97;
  float hf_pT = 1.;

  //Exceptions to the hf_ decay lengths above: these channels do NOT use the shared value
  float Lc_min_flight_distance = 0.004; //Lambda_c+ minimum, 40 um (c*tau is ~60 um)
  float Dp_max_flight_distance = 0.2; //D+ maximum, 2 mm (c*tau is ~312 um)
  float Ds_max_flight_distance = 0.2; //Ds+ maximum, 2 mm (D+ -> K K pi also lands in the Ds+ mass window)

};  // namespace HeavyFlavorReco'

using namespace HeavyFlavorReco;

void init_kfp_dependencies()
{
  //dE/dx needs TRKR_CLUSTER and CYLINDERCELLGEOM_SVTX which need to be in the DST or loaded from a geo file
  Fun4AllServer *se = Fun4AllServer::instance();

  GlobalVertexReco* gblvertex = new GlobalVertexReco();
  gblvertex->Verbosity(VERBOSITY_HF);
  se->registerSubsystem(gblvertex);


  if (get_trigger_info)
  {
    TriggerRunInfoReco *triggerruninforeco = new TriggerRunInfoReco();
    triggerruninforeco->UseEmulator(true);  // kfp_check: the daq database (ODBC) is not reachable locally; same stand-in prescales on both sides
    se->registerSubsystem(triggerruninforeco);
  }
}

void create_hf_directories(std::string reconstruction_name, std::string &final_output_dir, std::string &output_reco_file)
{
  std::string output_file_name = kfp_header + reconstruction_name + trailer;
  final_output_dir = output_dir + reconstruction_name + "/";
  std::string output_reco_dir = final_output_dir + processing_folder;
  output_reco_file = output_reco_dir + output_file_name;

  // csdebug: no shell (a path with a space or ; stays one path), and a failure stops the run
  // an existing folder is fine (a rerun); ROOT's mkdir returns -1 for it
  FileStat_t st;
  const bool isDir = gSystem->GetPathInfo(output_reco_dir.c_str(), st) == 0 && R_ISDIR(st.fMode);
  if (!isDir && gSystem->mkdir(output_reco_dir.c_str(), kTRUE) != 0)
  {
    std::cout << "CSDEBUG_ERROR cannot make the output folder " << output_reco_dir << std::endl;
    gSystem->Exit(1);
  }
}

// K_S0 -> pi+ pi-
void reconstruct_pipi_mass()
{
  Fun4AllServer *se = Fun4AllServer::instance();

  KFParticle_sPHENIX *kfparticle = new KFParticle_sPHENIX(pipi_reconstruction_name);
  kfparticle->Verbosity(VERBOSITY_HF);

  kfparticle->setDecayDescriptor(pipi_decay_descriptor);

  kfparticle->extrapolateTracksToSV(true);                    //differs: on

  kfparticle->saveOutput(save_kfpntuple);

  kfparticle->usePID(use_pid);
  kfparticle->setPIDacceptFraction(pid_frac);
  kfparticle->get_dEdx_info();
  kfparticle->dontUseGlobalVertex(dont_use_global_vertex);
  kfparticle->requireTrackVertexBunchCrossingMatch(require_track_and_vertex_match);
  kfparticle->getAllPVInfo(save_all_vtx_info);
  kfparticle->allowZeroMassTracks();
  kfparticle->use2Dmatching(use_2D_matching);
  kfparticle->getTriggerInfo(get_trigger_info);               //differs: trigger branches
  kfparticle->getDetectorInfo(get_detector_info);
  kfparticle->get_dEdx_info(get_dEdx_info);
  kfparticle->saveDST(true);                                  //differs: particles and tracks written to the node tree
  kfparticle->saveTrackContainer(true);
  kfparticle->setContainerName(pipi_reconstruction_name);
  kfparticle->saveParticleContainer(true);
  kfparticle->magFieldFile("FIELDMAP_TRACKING");
  if (doRescale) kfparticle->setTrackMapNodeName(momReweightTrackMap.c_str());

  //PV to SV cuts
  kfparticle->constrainToPrimaryVertex();
  kfparticle->setMotherPV_DCA_StdDev(unused_cuts_setMotherPV_DCA_StdDev);
  kfparticle->setFlightDistancechi2(unused_cuts_setFlightDistancechi2);
  kfparticle->setMinDIRA(lf_cuts_setMinDIRA);
  kfparticle->setMinDIRA_XY(unused_cuts_setMinDIRA_XY);
  kfparticle->setDecayLengthRange(lf_cuts_setDecayLengthRange_min, unused_cuts_setDecayLengthRange_max);
  kfparticle->setDecayLengthRange_XY(unused_cuts_setDecayLengthRange_XY_min, unused_cuts_setDecayLengthRange_XY_max);
  kfparticle->setDecayTimeRange_XY(unused_cuts_setDecayTimeRange_XY_min, unused_cuts_setDecayTimeRange_XY_max);
  kfparticle->setDecayTimeRange(unused_cuts_setDecayTimeRange_min, unused_cuts_setDecayTimeRange_max);
  kfparticle->setMinDecayTimeSignificance(unused_cuts_setMinDecayTimeSignificance);
  kfparticle->setMinDecayLengthSignificance(1.);              //differs: loose (decay length > 0.5 cm already)
  kfparticle->setMinDecayLengthSignificance_XY(1.);           //differs: loose
  kfparticle->setMinimumRadialSV(0.2);                        //differs: below the 0.5 cm decay-length cut

  //Track parameters
  kfparticle->setMinimumTrackPT(unused_cuts_setMinimumTrackPT);
  kfparticle->setMinimumTrackPV_DCA_StdDev(unused_cuts_setMinimumTrackPV_DCA_StdDev);
  kfparticle->setMinimumTrackPV_DCA_StdDev_XY(unused_cuts_setMinimumTrackPV_DCA_StdDev_XY);
  kfparticle->setMinimumTrackPV_DCA(unused_cuts_setMinimumTrackPV_DCA);
  kfparticle->setMinimumTrackPV_DCA_XY(lf_cuts_setMinimumTrackPV_DCA_XY);
  kfparticle->setMaximumTrackchi2nDOF(unused_cuts_setMaximumTrackchi2nDOF);
  kfparticle->setMinMVTXhits(lf_cuts_setMinMVTXhits);
  kfparticle->setMinINTThits(lf_cuts_setMinINTThits);
  kfparticle->setMinTPChits(lf_cuts_setMinTPChits);

  //Vertex parameters
  kfparticle->setMaximumVertexchi2nDOF(lf_cuts_setMaximumVertexchi2nDOF);
  kfparticle->setMaximumDaughterDCA(lf_cuts_setMaximumDaughterDCA);
  kfparticle->setMaximumDaughterDCA_XY(unused_cuts_setMaximumDaughterDCA_XY);

  //Parent parameters
  kfparticle->setMotherPT(unused_cuts_setMotherPT);
  kfparticle->setMinimumMass(KS0_mass[0]);
  kfparticle->setMaximumMass(KS0_mass[1]);
  kfparticle->setMaximumMotherVertexVolume(unused_cuts_setMaximumMotherVertexVolume);
  kfparticle->setOutputName(pipi_output_reco_file);

  se->registerSubsystem(kfparticle);
}

// phi -> K+ K-: dE/dx PID, selection by mass error, lightweight nTuple, global vertex map
void reconstruct_KK_mass()
{
  Fun4AllServer *se = Fun4AllServer::instance();

  KFParticle_sPHENIX *kfparticle = new KFParticle_sPHENIX(KK_reconstruction_name);

  kfparticle->setDecayDescriptor(KK_decay_descriptor);

  kfparticle->extrapolateTracksToSV(extrapolate_tracks_to_secondary_vertex);

  kfparticle->saveOutput(save_kfpntuple);
  kfparticle->saveLightweightNTuple(true);                    //differs: momentum-calibration branches only

  kfparticle->usePID(true);                                   //differs: dE/dx PID on the kaons
  kfparticle->setPIDacceptFraction(0.5);                      //loose band, the kaons are 0.1-0.7 GeV
  kfparticle->get_dEdx_info();
  kfparticle->dontUseGlobalVertex(false);                     //differs: GlobalVertexMap
  kfparticle->requireTrackVertexBunchCrossingMatch(require_track_and_vertex_match);
  kfparticle->getAllPVInfo(save_all_vtx_info);
  kfparticle->allowZeroMassTracks();
  kfparticle->use2Dmatching(use_2D_matching);
  kfparticle->getTriggerInfo(false);
  kfparticle->getDetectorInfo(get_detector_info);
  kfparticle->get_dEdx_info(get_dEdx_info);
  kfparticle->saveDST(save_tracks_to_DST);
  kfparticle->setContainerName(KK_reconstruction_name);
  kfparticle->saveParticleContainer(true);
  kfparticle->magFieldFile("FIELDMAP_TRACKING");
  if (doRescale) kfparticle->setTrackMapNodeName(momReweightTrackMap.c_str());

  //PV to SV cuts
  kfparticle->constrainToPrimaryVertex();
  kfparticle->selectMotherByMassError(true);                  //differs: best PV chosen by mass error
  kfparticle->setMotherPV_DCA_StdDev(100);
  kfparticle->setFlightDistancechi2(unused_cuts_setFlightDistancechi2);

  //Track parameters
  kfparticle->setMinimumTrackPT(0.1);
  kfparticle->setMaximumTrackPT(0.7);
  kfparticle->setMaximumTrackPTchi2(1000.);                   //differs: loose
  kfparticle->setMaximumTrackchi2nDOF(100.);
  kfparticle->setMinTPChits(25);
  kfparticle->setMinMVTXhits(1);
  kfparticle->setMinINTThits(0);

  //Vertex parameters
  kfparticle->setMaximumVertexchi2nDOF(lf_cuts_setMaximumVertexchi2nDOF);
  kfparticle->setMaximumDaughterDCA(0.05);
  kfparticle->setMaximumDaughterDCA_XY(100);

  //Parent parameters
  kfparticle->setMotherPT(0);
  kfparticle->setMinimumMass(phi_mass[0]);
  kfparticle->setMaximumMass(phi_mass[1]);
  kfparticle->setMaximumMotherVertexVolume(0.1);
  kfparticle->setOutputName(KK_output_reco_file);

  se->registerSubsystem(kfparticle);
}

// Lambda0 -> p pi-: no PV constraint, TPC-only tracks, 2D matching, track-track crossing match, minimal extra info
void reconstruct_ppi_mass()
{
  Fun4AllServer *se = Fun4AllServer::instance();

  KFParticle_sPHENIX *kfparticle = new KFParticle_sPHENIX(ppi_reconstruction_name);

  kfparticle->setDecayDescriptor(ppi_decay_descriptor);

  kfparticle->extrapolateTracksToSV(extrapolate_tracks_to_secondary_vertex);

  kfparticle->saveOutput(save_kfpntuple);

  kfparticle->usePID(use_pid);
  kfparticle->setPIDacceptFraction(pid_frac);
  kfparticle->dontUseGlobalVertex(dont_use_global_vertex);
  kfparticle->requireTrackVertexBunchCrossingMatch(false);    //differs
  kfparticle->requireBunchCrossingMatch(true);                //differs: the two tracks share a crossing
  kfparticle->getAllPVInfo(false);                            //differs
  kfparticle->allowZeroMassTracks(false);                     //differs
  kfparticle->use2Dmatching(true);                            //differs
  kfparticle->useTPConlyTracks(true);                         //differs: no MVTX/INTT hits on the daughters
  kfparticle->getTriggerInfo(false);
  kfparticle->getDetectorInfo(false);                         //differs
  kfparticle->get_dEdx_info(false);                           //differs
  kfparticle->saveDST(save_tracks_to_DST);
  kfparticle->setContainerName(ppi_reconstruction_name);
  kfparticle->saveParticleContainer(true);
  kfparticle->magFieldFile("FIELDMAP_TRACKING");
  if (doRescale) kfparticle->setTrackMapNodeName(momReweightTrackMap.c_str());

  //PV to SV cuts
  kfparticle->constrainToPrimaryVertex(false);                //differs: unconstrained mother
  kfparticle->setMotherPV_DCA_StdDev(unused_cuts_setMotherPV_DCA_StdDev);
  kfparticle->setFlightDistancechi2(2.);                      //differs: loose
  kfparticle->setMinDIRA(lf_cuts_setMinDIRA);
  kfparticle->setMinDIRA_XY(0.9);                             //differs: looser than the 3D 0.95
  kfparticle->setDecayLengthRange(lf_cuts_setDecayLengthRange_min, unused_cuts_setDecayLengthRange_max);
  kfparticle->setDecayLengthRange_XY(0.2, unused_cuts_setDecayLengthRange_XY_max); //differs: below the 3D 0.5 cm
  kfparticle->setDecayTimeRange_XY(unused_cuts_setDecayTimeRange_XY_min, unused_cuts_setDecayTimeRange_XY_max);
  kfparticle->setDecayTimeRange(unused_cuts_setDecayTimeRange_min, unused_cuts_setDecayTimeRange_max);
  kfparticle->setMinDecayTimeSignificance(unused_cuts_setMinDecayTimeSignificance);
  kfparticle->setMinDecayLengthSignificance(unused_cuts_setMinDecayLengthSignificance);
  kfparticle->setMinDecayLengthSignificance_XY(unused_cuts_setMinDecayLengthSignificance_XY);

  //Track parameters
  kfparticle->setMinimumTrackPT(unused_cuts_setMinimumTrackPT);
  kfparticle->setMinimumTrackPV_DCA_StdDev(unused_cuts_setMinimumTrackPV_DCA_StdDev);
  kfparticle->setMinimumTrackPV_DCA_StdDev_XY(unused_cuts_setMinimumTrackPV_DCA_StdDev_XY);
  kfparticle->setMinimumTrackPV_DCA(unused_cuts_setMinimumTrackPV_DCA);
  kfparticle->setMinimumTrackPV_DCA_XY(lf_cuts_setMinimumTrackPV_DCA_XY);
  kfparticle->setMaximumTrackchi2nDOF(unused_cuts_setMaximumTrackchi2nDOF);
  kfparticle->setMinMVTXhits(0);                              //TPC-only tracks
  kfparticle->setMinINTThits(0);
  kfparticle->setMinTPChits(lf_cuts_setMinTPChits);

  //Vertex parameters
  kfparticle->setMaximumVertexchi2nDOF(lf_cuts_setMaximumVertexchi2nDOF);
  kfparticle->setMaximumDaughterDCA(lf_cuts_setMaximumDaughterDCA);
  kfparticle->setMaximumDaughterDCA_XY(unused_cuts_setMaximumDaughterDCA_XY);

  //Parent parameters
  kfparticle->setMotherPT(unused_cuts_setMotherPT);
  kfparticle->setMinimumMass(L0_mass[0]);
  kfparticle->setMaximumMass(L0_mass[1]);
  kfparticle->setMaximumMotherVertexVolume(unused_cuts_setMaximumMotherVertexVolume);
  kfparticle->setOutputName(ppi_output_reco_file);

  se->registerSubsystem(kfparticle);
}

// D0 -> K- pi+: fake primary vertex
void reconstruct_Kpi_mass()
{
  Fun4AllServer *se = Fun4AllServer::instance();

  KFParticle_sPHENIX *kfparticle = new KFParticle_sPHENIX(Kpi_reconstruction_name);
  kfparticle->Verbosity(VERBOSITY_HF);

  kfparticle->setDecayDescriptor(Kpi_decay_descriptor);

  kfparticle->extrapolateTracksToSV(extrapolate_tracks_to_secondary_vertex);

  kfparticle->saveOutput(save_kfpntuple);

  kfparticle->usePID(use_pid);
  kfparticle->setPIDacceptFraction(pid_frac);
  kfparticle->get_dEdx_info();
  kfparticle->useFakePrimaryVertex(true);                     //differs: no vertex map, one fake PV
  kfparticle->dontUseGlobalVertex(dont_use_global_vertex);
  kfparticle->requireTrackVertexBunchCrossingMatch(false);    //differs: the fake PV has no crossing
  kfparticle->getAllPVInfo(false);                            //differs: there is only the fake PV
  kfparticle->allowZeroMassTracks();
  kfparticle->use2Dmatching(use_2D_matching);
  kfparticle->getTriggerInfo(false);
  kfparticle->getDetectorInfo(get_detector_info);
  kfparticle->get_dEdx_info(get_dEdx_info);
  kfparticle->saveDST(save_tracks_to_DST);
  kfparticle->setContainerName(Kpi_reconstruction_name);
  kfparticle->saveParticleContainer(true);
  kfparticle->magFieldFile("FIELDMAP_TRACKING");
  if (doRescale) kfparticle->setTrackMapNodeName(momReweightTrackMap.c_str());

  //PV to SV cuts: the fake PV is not where the collision was, so every PV-dependent cut is opened up
  kfparticle->constrainToPrimaryVertex();
  kfparticle->setMotherPV_DCA_StdDev(unused_cuts_setMotherPV_DCA_StdDev);
  kfparticle->setMotherPV_DCA(unused_cuts_setMotherPV_DCA);           //differs: off
  kfparticle->setMotherPV_DCA_XY(unused_cuts_setMotherPV_DCA_XY);
  kfparticle->setFlightDistancechi2(unused_cuts_setFlightDistancechi2);
  kfparticle->setMinDIRA(unused_cuts_setMinDIRA);                     //differs: off
  kfparticle->setMinDIRA_XY(unused_cuts_setMinDIRA_XY);
  kfparticle->setDecayLengthRange(-10., unused_cuts_setDecayLengthRange_max); //differs: off
  kfparticle->setDecayLengthRange_XY(unused_cuts_setDecayLengthRange_XY_min, unused_cuts_setDecayLengthRange_XY_max);
  kfparticle->setDecayTimeRange_XY(unused_cuts_setDecayTimeRange_XY_min, unused_cuts_setDecayTimeRange_XY_max);
  kfparticle->setDecayTimeRange(unused_cuts_setDecayTimeRange_min, unused_cuts_setDecayTimeRange_max);
  kfparticle->setMinDecayTimeSignificance(unused_cuts_setMinDecayTimeSignificance);
  kfparticle->setMinDecayLengthSignificance(unused_cuts_setMinDecayLengthSignificance);
  kfparticle->setMinDecayLengthSignificance_XY(unused_cuts_setMinDecayLengthSignificance_XY);

  //Track parameters
  kfparticle->setMinimumTrackPT(unused_cuts_setMinimumTrackPT);
  kfparticle->setMinimumTrackPV_DCA_StdDev(unused_cuts_setMinimumTrackPV_DCA_StdDev);
  kfparticle->setMinimumTrackPV_DCA_StdDev_XY(unused_cuts_setMinimumTrackPV_DCA_StdDev_XY);
  kfparticle->setMinimumTrackPV_DCA(unused_cuts_setMinimumTrackPV_DCA);       //differs: off
  kfparticle->setMinimumTrackPV_DCA_XY(unused_cuts_setMinimumTrackPV_DCA);    //differs: off
  kfparticle->setMaximumTrackchi2nDOF(300.);
  kfparticle->setMinMVTXhits(1);
  kfparticle->setMinINTThits(1);
  kfparticle->setMinTPChits(25);

  //Vertex parameters
  kfparticle->setMaximumVertexchi2nDOF(FLT_MAX); //SV chi2/nDoF cut rejects signal, keep off
  kfparticle->setMaximumDaughterDCA(hf_track_to_track_DCA);
  kfparticle->setMaximumDaughterDCA_XY(1.);

  //Parent parameters
  kfparticle->setMotherPT(hf_pT);
  kfparticle->setMinimumMass(D0_mass[0]);
  kfparticle->setMaximumMass(D0_mass[1]);
  kfparticle->setMaximumMotherVertexVolume(0.1);
  kfparticle->setOutputName(Kpi_output_reco_file);

  se->registerSubsystem(kfparticle);
}

// D+ -> K- pi+ pi+: ordered prongs, SV extrapolation, significance and decay-time cuts
void reconstruct_Kpipi_mass()
{
  Fun4AllServer *se = Fun4AllServer::instance();

  KFParticle_sPHENIX *kfparticle = new KFParticle_sPHENIX(Kpipi_reconstruction_name);
  kfparticle->Verbosity(VERBOSITY_HF);

  kfparticle->setDecayDescriptor(Kpipi_decay_descriptor);

  kfparticle->extrapolateTracksToSV(true);                    //differs: on
  kfparticle->useOrderedProngCombinations(true);              //differs

  kfparticle->saveOutput(save_kfpntuple);

  kfparticle->usePID(use_pid);
  kfparticle->setPIDacceptFraction(pid_frac);
  kfparticle->dontUseGlobalVertex(dont_use_global_vertex);
  kfparticle->requireTrackVertexBunchCrossingMatch(require_track_and_vertex_match);
  kfparticle->getAllPVInfo(save_all_vtx_info);
  kfparticle->allowZeroMassTracks();
  kfparticle->use2Dmatching(use_2D_matching);
  kfparticle->getTriggerInfo(false);
  kfparticle->getDetectorInfo(get_detector_info);
  kfparticle->get_dEdx_info(false);                           //differs
  kfparticle->saveDST(save_tracks_to_DST);
  kfparticle->setContainerName(Kpipi_reconstruction_name);
  kfparticle->saveParticleContainer(true);
  kfparticle->magFieldFile("FIELDMAP_TRACKING");
  if (doRescale) kfparticle->setTrackMapNodeName(momReweightTrackMap.c_str());

  //PV to SV cuts
  kfparticle->constrainToPrimaryVertex();
  kfparticle->setMotherPV_DCA_StdDev(unused_cuts_setMotherPV_DCA_StdDev);
  kfparticle->setMotherPV_DCA_StdDev_XY(1000.);               //differs: loose
  kfparticle->setMotherPV_DCA(hf_mother_PV_DCA);
  kfparticle->setMotherPV_DCA_XY(0.1);                        //differs: looser than the 3D 0.02 cm
  kfparticle->setFlightDistancechi2(unused_cuts_setFlightDistancechi2);
  kfparticle->setMinDIRA(hf_min_dira);
  kfparticle->setMinDIRA_XY(unused_cuts_setMinDIRA_XY);
  kfparticle->setDecayLengthRange(hf_min_flight_distance, Dp_max_flight_distance); //Dp_max_flight_distance, not hf_max_flight_distance
  kfparticle->setDecayLengthRange_XY(unused_cuts_setDecayLengthRange_XY_min, unused_cuts_setDecayLengthRange_XY_max);
  kfparticle->setDecayTimeRange_XY(-1000., 1000.);            //differs: loose window
  kfparticle->setDecayTimeRange(-1000., 1000.);               //differs: loose window
  kfparticle->setMinDecayTimeSignificance(0.);                //differs: positive decay time
  kfparticle->setMinDecayLengthSignificance(unused_cuts_setMinDecayLengthSignificance);
  kfparticle->setMinDecayLengthSignificance_XY(unused_cuts_setMinDecayLengthSignificance_XY);

  //Track parameters
  kfparticle->setMinimumTrackPT(unused_cuts_setMinimumTrackPT);
  kfparticle->setMinimumTrackPV_DCA_StdDev(0.5);              //differs: loose
  kfparticle->setMinimumTrackPV_DCA_StdDev_XY(0.5);           //differs: loose
  kfparticle->setMinimumTrackPV_DCA(hf_daughter_PV_DCA);
  kfparticle->setMinimumTrackPV_DCA_XY(hf_daughter_PV_DCA_XY);
  kfparticle->setMaximumTrackchi2nDOF(300.);
  kfparticle->setMinMVTXhits(1);
  kfparticle->setMinINTThits(1);
  kfparticle->setMinTPChits(25);

  //Vertex parameters
  kfparticle->setMaximumVertexchi2nDOF(1000.);                //differs: loose
  kfparticle->setMaximumDaughterDCA(hf_track_to_track_DCA);
  kfparticle->setMaximumDaughterDCA_XY(1.);

  //Parent parameters
  kfparticle->setMotherPT(hf_pT);
  kfparticle->setMinimumMass(Dp_mass[0]);
  kfparticle->setMaximumMass(Dp_mass[1]);
  kfparticle->setMaximumMotherVertexVolume(0.1);
  kfparticle->setOutputName(Kpipi_output_reco_file);

  se->registerSubsystem(kfparticle);
}

// D_s+ -> {phi -> K+ K-} pi+: intermediate WITHOUT mass constraint
void reconstruct_KKpi_mass()
{
  Fun4AllServer *se = Fun4AllServer::instance();

  KFParticle_sPHENIX *kfparticle = new KFParticle_sPHENIX(KKpi_reconstruction_name);
  kfparticle->Verbosity(VERBOSITY_HF);

  kfparticle->setDecayDescriptor(KKpi_decay_descriptor);

  kfparticle->extrapolateTracksToSV(extrapolate_tracks_to_secondary_vertex);

  kfparticle->saveOutput(save_kfpntuple);

  kfparticle->usePID(use_pid);
  kfparticle->setPIDacceptFraction(pid_frac);
  kfparticle->get_dEdx_info();
  kfparticle->dontUseGlobalVertex(dont_use_global_vertex);
  kfparticle->requireTrackVertexBunchCrossingMatch(require_track_and_vertex_match);
  kfparticle->getAllPVInfo(save_all_vtx_info);
  kfparticle->allowZeroMassTracks();
  kfparticle->use2Dmatching(use_2D_matching);
  kfparticle->getTriggerInfo(false);
  kfparticle->getDetectorInfo(false);                         //differs
  kfparticle->get_dEdx_info(get_dEdx_info);
  kfparticle->saveDST(save_tracks_to_DST);
  kfparticle->setContainerName(KKpi_reconstruction_name);
  kfparticle->saveParticleContainer(true);
  kfparticle->magFieldFile("FIELDMAP_TRACKING");
  if (doRescale) kfparticle->setTrackMapNodeName(momReweightTrackMap.c_str());

  //PV to SV cuts
  kfparticle->constrainToPrimaryVertex();
  kfparticle->setMotherPV_DCA_StdDev(unused_cuts_setMotherPV_DCA_StdDev);
  kfparticle->setMotherPV_DCA(hf_mother_PV_DCA);
  kfparticle->setMotherPV_DCA_XY(unused_cuts_setMotherPV_DCA_XY);
  kfparticle->setFlightDistancechi2(unused_cuts_setFlightDistancechi2);
  kfparticle->setMinDIRA(hf_min_dira);
  kfparticle->setMinDIRA_XY(unused_cuts_setMinDIRA_XY);
  kfparticle->setDecayLengthRange(hf_min_flight_distance, Ds_max_flight_distance); //Ds_max_flight_distance, not hf_max_flight_distance
  kfparticle->setDecayLengthRange_XY(unused_cuts_setDecayLengthRange_XY_min, unused_cuts_setDecayLengthRange_XY_max);
  kfparticle->setDecayTimeRange_XY(unused_cuts_setDecayTimeRange_XY_min, unused_cuts_setDecayTimeRange_XY_max);
  kfparticle->setDecayTimeRange(unused_cuts_setDecayTimeRange_min, unused_cuts_setDecayTimeRange_max);
  kfparticle->setMinDecayTimeSignificance(unused_cuts_setMinDecayTimeSignificance);
  kfparticle->setMinDecayLengthSignificance(0.5);             //differs: loose
  kfparticle->setMinDecayLengthSignificance_XY(unused_cuts_setMinDecayLengthSignificance_XY);

  //Track parameters
  kfparticle->setMinimumTrackPT(unused_cuts_setMinimumTrackPT);
  kfparticle->setMinimumTrackPV_DCA_StdDev(unused_cuts_setMinimumTrackPV_DCA_StdDev);
  kfparticle->setMinimumTrackPV_DCA_StdDev_XY(unused_cuts_setMinimumTrackPV_DCA_StdDev_XY);
  kfparticle->setMinimumTrackPV_DCA(hf_daughter_PV_DCA);
  kfparticle->setMinimumTrackPV_DCA_XY(hf_daughter_PV_DCA_XY);
  kfparticle->setMaximumTrackchi2nDOF(300.);
  kfparticle->setMinMVTXhits(1);
  kfparticle->setMinINTThits(1);
  kfparticle->setMinTPChits(25);

  //Vertex parameters
  kfparticle->setMaximumVertexchi2nDOF(FLT_MAX); //SV chi2/nDoF cut rejects signal, keep off
  kfparticle->setMaximumDaughterDCA(hf_track_to_track_DCA);
  kfparticle->setMaximumDaughterDCA_XY(1.);

  //Parent parameters
  kfparticle->setMotherPT(hf_pT);
  kfparticle->setMinimumMass(Ds_mass[0]);
  kfparticle->setMaximumMass(Ds_mass[1]);
  kfparticle->setMaximumMotherVertexVolume(0.1);

  //Intermediate phi: no mass constraint (the Xi- channel constrains its Lambda0), PV cuts open
  kfparticle->constrainIntermediateMasses(false);

  std::vector<std::pair<float, float>> intermediate_mass_range = {{Ds_phi_intermediate_mass[0], Ds_phi_intermediate_mass[1]}};
  kfparticle->setIntermediateMassRange(intermediate_mass_range);

  std::vector<float> intermediate_min_pt = {0.2};
  kfparticle->setIntermediateMinPT(intermediate_min_pt);

  // Range setters, not setIntermediateMinPV_DCA*: those fill only the minimum and the selection then reads the
  // empty maximum vector (KFParticle_eventReconstruction.cc:471), a segfault in both builds
  std::vector<std::pair<float, float>> intermediate_PV_DCA_range = {{-1., FLT_MAX}};
  kfparticle->setIntermediatePV_DCARange(intermediate_PV_DCA_range);
  kfparticle->setIntermediatePV_DCARange_XY(intermediate_PV_DCA_range);

  std::vector<std::pair<float, float>> intermediate_PV_DCA_StdDev_range = {{-1., FLT_MAX}};
  kfparticle->setIntermediatePV_DCA_StdDevRange(intermediate_PV_DCA_StdDev_range);
  kfparticle->setIntermediatePV_DCA_StdDevRange_XY(intermediate_PV_DCA_StdDev_range);

  std::vector<float> intermediate_min_dira = {-1.1};
  kfparticle->setIntermediateMinDIRA(intermediate_min_dira);

  std::vector<float> intermediate_min_FDchi2 = {-1.};
  kfparticle->setIntermediateMinFDchi2(intermediate_min_FDchi2);

  std::vector<float> intermediate_max_vertex_vol = {1.1};
  kfparticle->setIntermediateMaxVertexVolume(intermediate_max_vertex_vol);

  kfparticle->setOutputName(KKpi_output_reco_file);

  se->registerSubsystem(kfparticle);
}

// Lambda_c+ -> p K- pi+: forced mixed event
void reconstruct_pKpi_mass()
{
  Fun4AllServer *se = Fun4AllServer::instance();

  KFParticle_sPHENIX *kfparticle = new KFParticle_sPHENIX(pKpi_reconstruction_name);
  kfparticle->Verbosity(VERBOSITY_HF);

  kfparticle->setDecayDescriptor(pKpi_decay_descriptor);

  kfparticle->extrapolateTracksToSV(extrapolate_tracks_to_secondary_vertex);

  kfparticle->saveOutput(save_kfpntuple);

  kfparticle->usePID(use_pid);
  kfparticle->setPIDacceptFraction(pid_frac);
  kfparticle->get_dEdx_info();
  kfparticle->dontUseGlobalVertex(dont_use_global_vertex);
  kfparticle->requireTrackVertexBunchCrossingMatch(require_track_and_vertex_match); //overridden by forceMixedEvent
  kfparticle->forceMixedEvent(true);                          //differs: daughters from different crossings
  kfparticle->getAllPVInfo(save_all_vtx_info);
  kfparticle->allowZeroMassTracks();
  kfparticle->use2Dmatching(use_2D_matching);
  kfparticle->getTriggerInfo(false);
  kfparticle->getDetectorInfo(get_detector_info);
  kfparticle->get_dEdx_info(get_dEdx_info);
  kfparticle->saveDST(save_tracks_to_DST);
  kfparticle->setContainerName(pKpi_reconstruction_name);
  kfparticle->saveParticleContainer(true);
  kfparticle->magFieldFile("FIELDMAP_TRACKING");
  if (doRescale) kfparticle->setTrackMapNodeName(momReweightTrackMap.c_str());

  //PV to SV cuts
  kfparticle->constrainToPrimaryVertex();
  kfparticle->setMotherPV_DCA_StdDev(unused_cuts_setMotherPV_DCA_StdDev);
  kfparticle->setMotherPV_DCA(hf_mother_PV_DCA);
  kfparticle->setMotherPV_DCA_XY(unused_cuts_setMotherPV_DCA_XY);
  kfparticle->setFlightDistancechi2(unused_cuts_setFlightDistancechi2);
  kfparticle->setMinDIRA(hf_min_dira);
  kfparticle->setMinDIRA_XY(unused_cuts_setMinDIRA_XY);
  kfparticle->setDecayLengthRange(Lc_min_flight_distance, hf_max_flight_distance); //Lc_min_flight_distance, not hf_min_flight_distance
  kfparticle->setDecayLengthRange_XY(unused_cuts_setDecayLengthRange_XY_min, unused_cuts_setDecayLengthRange_XY_max);
  kfparticle->setDecayTimeRange_XY(unused_cuts_setDecayTimeRange_XY_min, unused_cuts_setDecayTimeRange_XY_max);
  kfparticle->setDecayTimeRange(unused_cuts_setDecayTimeRange_min, unused_cuts_setDecayTimeRange_max);
  kfparticle->setMinDecayTimeSignificance(unused_cuts_setMinDecayTimeSignificance);
  kfparticle->setMinDecayLengthSignificance(unused_cuts_setMinDecayLengthSignificance);
  kfparticle->setMinDecayLengthSignificance_XY(unused_cuts_setMinDecayLengthSignificance_XY);

  //Track parameters
  kfparticle->setMinimumTrackPT(unused_cuts_setMinimumTrackPT);
  kfparticle->setMinimumTrackPV_DCA_StdDev(unused_cuts_setMinimumTrackPV_DCA_StdDev);
  kfparticle->setMinimumTrackPV_DCA_StdDev_XY(unused_cuts_setMinimumTrackPV_DCA_StdDev_XY);
  kfparticle->setMinimumTrackPV_DCA(hf_daughter_PV_DCA);
  kfparticle->setMinimumTrackPV_DCA_XY(hf_daughter_PV_DCA_XY);
  kfparticle->setMaximumTrackchi2nDOF(300.);
  kfparticle->setMinMVTXhits(1);
  kfparticle->setMinINTThits(1);
  kfparticle->setMinTPChits(25);
  kfparticle->setMinTPOThits(0);                              //differs: set explicitly

  //Vertex parameters
  kfparticle->setMaximumVertexchi2nDOF(FLT_MAX); //SV chi2/nDoF cut rejects signal, keep off
  kfparticle->setMaximumDaughterDCA(hf_track_to_track_DCA);
  kfparticle->setMaximumDaughterDCA_XY(1.);

  //Parent parameters
  kfparticle->setMotherPT(hf_pT);
  kfparticle->setMinimumMass(Lc_mass[0]);
  kfparticle->setMaximumMass(Lc_mass[1]);
  kfparticle->setMaximumMotherVertexVolume(0.5);              //differs: looser than the others' 0.1
  kfparticle->setOutputName(pKpi_output_reco_file);

  se->registerSubsystem(kfparticle);
}

// gamma -> e+ e-: calo info and track-EMCal matching
void reconstruct_ee_mass()
{
  Fun4AllServer *se = Fun4AllServer::instance();

  KFParticle_sPHENIX *kfparticle = new KFParticle_sPHENIX(ee_reconstruction_name);

  kfparticle->setDecayDescriptor(ee_decay_descriptor);

  kfparticle->extrapolateTracksToSV(extrapolate_tracks_to_secondary_vertex);

  kfparticle->saveOutput(save_kfpntuple);

  //kfparticle->usePID(use_pid);
  //kfparticle->setPIDacceptFraction(pid_frac);
  kfparticle->dontUseGlobalVertex(false);
  kfparticle->requireTrackVertexBunchCrossingMatch(false);
  kfparticle->getAllPVInfo(false);
  kfparticle->allowZeroMassTracks();
  kfparticle->use2Dmatching(use_2D_matching);
  kfparticle->getTriggerInfo(false);
  kfparticle->getDetectorInfo(get_detector_info);
  kfparticle->get_dEdx_info(get_dEdx_info);
  kfparticle->getCaloInfo(get_calo_info);
  kfparticle->saveDST(save_tracks_to_DST);
  kfparticle->setContainerName(ee_reconstruction_name);
  kfparticle->saveParticleContainer(true);
  kfparticle->magFieldFile("FIELDMAP_TRACKING");
  if (doRescale) kfparticle->setTrackMapNodeName(momReweightTrackMap.c_str());

  //PV to SV cuts
  kfparticle->constrainToPrimaryVertex();
  kfparticle->setMotherPV_DCA_StdDev(unused_cuts_setMotherPV_DCA_StdDev);
  kfparticle->setFlightDistancechi2(unused_cuts_setFlightDistancechi2);
  kfparticle->setMinDIRA(unused_cuts_setMinDIRA);
  kfparticle->setMinDIRA_XY(unused_cuts_setMinDIRA_XY);
  kfparticle->setDecayLengthRange(0., unused_cuts_setDecayLengthRange_max);
  kfparticle->setDecayLengthRange_XY(-10000, unused_cuts_setDecayLengthRange_XY_max);
  kfparticle->setDecayTimeRange_XY(unused_cuts_setDecayTimeRange_XY_min, unused_cuts_setDecayTimeRange_XY_max);
  kfparticle->setDecayTimeRange(unused_cuts_setDecayTimeRange_min, unused_cuts_setDecayTimeRange_max);
  kfparticle->setMinDecayTimeSignificance(unused_cuts_setMinDecayTimeSignificance);
  kfparticle->setMinDecayLengthSignificance(unused_cuts_setMinDecayLengthSignificance);
  kfparticle->setMinDecayLengthSignificance_XY(unused_cuts_setMinDecayLengthSignificance_XY);

  //Track parameters
  kfparticle->bunchCrossingZeroOnly(true);
  kfparticle->setMinimumTrackPT(0.2);
  kfparticle->setMaximumTrackPTchi2(unused_cuts_setMaximumTrackPTchi2);
  kfparticle->setMinimumTrackPV_DCA_StdDev(unused_cuts_setMinimumTrackPV_DCA_StdDev);
  kfparticle->setMinimumTrackPV_DCA_StdDev_XY(unused_cuts_setMinimumTrackPV_DCA_StdDev_XY);
  kfparticle->setMinimumTrackPV_DCA(unused_cuts_setMinimumTrackPV_DCA);
  kfparticle->setMinimumTrackPV_DCA_XY(-100.);
  kfparticle->setMaximumTrackchi2nDOF(300.);
  kfparticle->setMinMVTXhits(0);
  kfparticle->setMinINTThits(0);
  kfparticle->setMinTPChits(25);

  //Track-Calo matching
  kfparticle->set_emcal_radius_user(cemc_proj_radius);
  //narrow window
  kfparticle->set_dphi_cut_low(-0.02); //rad
  kfparticle->set_dphi_cut_high(0.09); //rad
  kfparticle->set_dz_cut_low(-4); //cm
  kfparticle->set_dz_cut_high(4); //cm
  //loose window
  /*
  kfparticle->set_dphi_cut_low(-0.2); //rad
  kfparticle->set_dphi_cut_high(0.2); //rad
  kfparticle->set_dz_cut_low(-10); //cm
  kfparticle->set_dz_cut_high(10); //cm
  */
  kfparticle->set_emcal_e_low_cut(0.2); //GeV
  kfparticle->requireTrackEMCalMatch(true);

  //Vertex parameters
  kfparticle->setMaximumVertexchi2nDOF(FLT_MAX);
  kfparticle->setMaximumDaughterDCA(0.5);
  kfparticle->setMaximumDaughterDCA_XY(100);

  //Parent parameters
  kfparticle->setMotherPT(0);
  kfparticle->setMinimumMass(ee_mass[0]);
  kfparticle->setMaximumMass(ee_mass[1]);
  kfparticle->setMaximumMotherVertexVolume(0.1);

  kfparticle->setOutputName(ee_output_reco_file);

  se->registerSubsystem(kfparticle);
}

// Xi- -> {Lambda0 -> p pi-} pi-: intermediate with mass constraint, intermediate cuts as ranges, saveDST, trigger info
void reconstruct_Lambdapi_mass()
{
  Fun4AllServer *se = Fun4AllServer::instance();

  KFParticle_sPHENIX *kfparticle = new KFParticle_sPHENIX(Lambdapi_reconstruction_name);
  kfparticle->Verbosity(VERBOSITY_HF);

  kfparticle->setDecayDescriptor(Lambdapi_decay_descriptor);

  kfparticle->extrapolateTracksToSV(extrapolate_tracks_to_secondary_vertex);

  kfparticle->saveOutput(save_kfpntuple);

  kfparticle->usePID(use_pid);
  kfparticle->setPIDacceptFraction(pid_frac);
  kfparticle->get_dEdx_info();
  kfparticle->dontUseGlobalVertex(dont_use_global_vertex);
  kfparticle->requireTrackVertexBunchCrossingMatch(require_track_and_vertex_match);
  kfparticle->getAllPVInfo(save_all_vtx_info);
  kfparticle->allowZeroMassTracks();
  kfparticle->use2Dmatching(use_2D_matching);
  kfparticle->getTriggerInfo(get_trigger_info);               //differs: trigger branches
  kfparticle->getDetectorInfo(get_detector_info);
  kfparticle->get_dEdx_info(get_dEdx_info);
  kfparticle->saveDST(true);                                  //differs: particles written to the node tree
  kfparticle->setContainerName(Lambdapi_reconstruction_name);
  kfparticle->saveParticleContainer(true);
  kfparticle->magFieldFile("FIELDMAP_TRACKING");
  if (doRescale) kfparticle->setTrackMapNodeName(momReweightTrackMap.c_str());

  kfparticle->bunchCrossingZeroOnly(true);

  //PV to SV cuts
  kfparticle->constrainToPrimaryVertex();
  kfparticle->setMotherPV_DCA_StdDev(unused_cuts_setMotherPV_DCA_StdDev);
  kfparticle->setFlightDistancechi2(unused_cuts_setFlightDistancechi2);
  kfparticle->setMinDIRA(lf_cuts_setMinDIRA);
  kfparticle->setMinDIRA_XY(unused_cuts_setMinDIRA_XY);
  kfparticle->setDecayLengthRange(0.15, unused_cuts_setDecayLengthRange_max);
  kfparticle->setDecayLengthRange_XY(unused_cuts_setDecayLengthRange_XY_min, unused_cuts_setDecayLengthRange_XY_max);
  kfparticle->setDecayTimeRange_XY(unused_cuts_setDecayTimeRange_XY_min, unused_cuts_setDecayTimeRange_XY_max);
  kfparticle->setDecayTimeRange(unused_cuts_setDecayTimeRange_min, unused_cuts_setDecayTimeRange_max);
  kfparticle->setMinDecayTimeSignificance(unused_cuts_setMinDecayTimeSignificance);
  kfparticle->setMinDecayLengthSignificance(unused_cuts_setMinDecayLengthSignificance);
  kfparticle->setMinDecayLengthSignificance_XY(unused_cuts_setMinDecayLengthSignificance_XY);

  //Track parameters
  kfparticle->setMinimumTrackPT(unused_cuts_setMinimumTrackPT);
  kfparticle->setMinimumTrackPV_DCA_StdDev(unused_cuts_setMinimumTrackPV_DCA_StdDev);
  kfparticle->setMinimumTrackPV_DCA_StdDev_XY(unused_cuts_setMinimumTrackPV_DCA_StdDev_XY);
  kfparticle->setMinimumTrackPV_DCA(unused_cuts_setMinimumTrackPV_DCA);
  kfparticle->setMinimumTrackPV_DCA_XY(lf_cuts_setMinimumTrackPV_DCA_XY);
  kfparticle->setMaximumTrackchi2nDOF(unused_cuts_setMaximumTrackchi2nDOF);
  kfparticle->setMinMVTXhits(lf_cuts_setMinMVTXhits);
  kfparticle->setMinINTThits(lf_cuts_setMinINTThits);
  kfparticle->setMinTPChits(lf_cuts_setMinTPChits);

  //Vertex parameters
  kfparticle->setMaximumVertexchi2nDOF(lf_cuts_setMaximumVertexchi2nDOF);
  kfparticle->setMaximumDaughterDCA(lf_cuts_setMaximumDaughterDCA);
  kfparticle->setMaximumDaughterDCA_XY(unused_cuts_setMaximumDaughterDCA_XY);

  //Parent parameters
  kfparticle->setMotherPT(unused_cuts_setMotherPT);
  kfparticle->setMinimumMass(Xi_mass[0]);
  kfparticle->setMaximumMass(Xi_mass[1]);
  kfparticle->setMaximumMotherVertexVolume(0.1);

  //Intermediate parameters
  kfparticle->constrainIntermediateMasses(constrain_lambda_mass);

  std::vector<std::pair<float, float>> intermediate_mass_range;
  intermediate_mass_range.push_back(std::make_pair(Xi_L0_intermediate_mass[0], Xi_L0_intermediate_mass[1]));
  kfparticle->setIntermediateMassRange(intermediate_mass_range);

  std::vector<float> intermediate_min_pt = {0.0};
  kfparticle->setIntermediateMinPT(intermediate_min_pt);

  std::vector<std::pair<float, float>> intermediate_PV_DCA_range;
  intermediate_PV_DCA_range.push_back(std::make_pair(-1., FLT_MAX));
  kfparticle->setIntermediatePV_DCARange(intermediate_PV_DCA_range);

  std::vector<std::pair<float, float>> intermediate_PV_DCAchi2_range;
  intermediate_PV_DCAchi2_range.push_back(std::make_pair(0., 400.));
  kfparticle->setIntermediatePV_DCA_StdDevRange(intermediate_PV_DCAchi2_range);

  kfparticle->setIntermediatePV_DCARange_XY(intermediate_PV_DCA_range);
  kfparticle->setIntermediatePV_DCA_StdDevRange_XY(intermediate_PV_DCAchi2_range);

  //differs: intermediate decay length and time ranges, open enough to keep every Lambda0 from a Xi-
  std::vector<std::pair<float, float>> intermediate_decayLength_range = {{-10., FLT_MAX}};
  kfparticle->setIntermediateDecayLengthRange(intermediate_decayLength_range);
  kfparticle->setIntermediateDecayLengthRange_XY(intermediate_decayLength_range);

  std::vector<std::pair<float, float>> intermediate_decayTime_range = {{-10000., FLT_MAX}};
  kfparticle->setIntermediateDecayTimeRange(intermediate_decayTime_range);
  kfparticle->setIntermediateDecayTimeRange_XY(intermediate_decayTime_range);

  std::vector<float> intermediate_min_dira = {0.90};
  kfparticle->setIntermediateMinDIRA(intermediate_min_dira);

  std::vector<float> intermediate_min_FDchi2 = {-1.};
  kfparticle->setIntermediateMinFDchi2(intermediate_min_FDchi2);

  std::vector<float> intermediate_max_vertex_vol = {1.1};
  kfparticle->setIntermediateMaxVertexVolume(intermediate_max_vertex_vol);

  kfparticle->setOutputName(Lambdapi_output_reco_file);

  se->registerSubsystem(kfparticle);
}

void end_kfparticle(std::string full_file_name, std::string final_path)
{
  // csdebug: an absent output (no candidates) is expected; a present one must move, read access or not
  if (!gSystem->AccessPathName(full_file_name.c_str(), kFileExists))
  {
    // csdebug: no shell, and a failed move is reported instead of leaving the output behind unnoticed
    std::string destination = final_path + full_file_name.substr(full_file_name.find_last_of('/') + 1);
    if (gSystem->Rename(full_file_name.c_str(), destination.c_str()) != 0)
    {
      std::cout << "CSDEBUG_ERROR cannot move " << full_file_name << " to " << destination << std::endl;
      gSystem->Exit(1);
    }
  }
}
