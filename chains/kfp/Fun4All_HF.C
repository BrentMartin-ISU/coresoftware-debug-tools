#include <fun4all/Fun4AllUtils.h>
#include <G4_ActsGeom.C>
#include <G4_Global.C>
#include <G4_Magnet.C>
#include <G4_Mbd.C>
#include <GlobalVariables.C>
#include <Trkr_Clustering.C>
#include <Trkr_LaserClustering.C>
#include <Trkr_Reco.C>
#include <Trkr_RecoInit.C>
#include <Trkr_TpcReadoutInit.C>
#include <Calo_Calib.C>

#include <ffamodules/CDBInterface.h>

#include <fun4all/DBInterface.h>  // csdebug: where an input's name points
#include <fun4all/Fun4AllDstInputManager.h>
#include <fun4all/Fun4AllDstOutputManager.h>
#include <fun4all/Fun4AllInputManager.h>
#include <fun4all/Fun4AllOutputManager.h>
#include <fun4all/Fun4AllRunNodeInputManager.h>
#include <fun4all/Fun4AllServer.h>
#include <fun4all/Fun4AllSyncManager.h>  // csdebug: tells an aborted run from used-up input

#include <phool/recoConsts.h>
#include <phgarfield/PHGarfield.h>
#include <tpcconditions/TpcConditionsReco.h>

#include <tpctrackreco/TpcCrossingFinder.h>
#include <tpctrackreco/TpcPolyClusterTrkrClusterConverter.h>
#include <tpctrackreco/TpcPolyTrackSeedConverter.h>
#include <tpctrackreco/Tpc_AssembledTrackReco.h>
#include <tpctrackreco/Tpc_ModuleTrackReco.h>
#include <tpctrackreco/Tpc_PolyClusterizer.h>
#include <tpctrackreco/Tpc_PolyTrackReco.h>
#include <tpctrackreco/Tpc_PolyTrackVertexer.h>

#include <trackreco/PHActsTrackProjection.h>
#include <trackreco/DSTClusterPruning.h>

#include <caloreco/RawClusterBuilderTemplate.h>

#include <kfparticle_sphenix/KFParticle_sPHENIX.h>
#include <nnscalemap/nnscalemap.h>

#include <stdio.h>

#include <TClassEdit.h>  // csdebug: module class names
#include <TFile.h>       // csdebug: opens a listed file once, to know it is readable

#include <cstdlib>
#include <memory>
#include <set>
#include <typeinfo>

#include "HF_selections.C"

using namespace HeavyFlavorReco;

R__LOAD_LIBRARY(libfun4all.so)
R__LOAD_LIBRARY(libffamodules.so)
R__LOAD_LIBRARY(libphool.so)
R__LOAD_LIBRARY(libcdbobjects.so)
R__LOAD_LIBRARY(libPHGarfield.so)
R__LOAD_LIBRARY(libtpctrackreco.so)
R__LOAD_LIBRARY(libNNScaleMap.so)

bool IsListFile = false;
bool IsDstFile = false;
bool DoUnpacking = false;
bool DoClustering = false;
bool DoSeeding = false;
bool DoFitting = false;

// csdebug: the kind of DST from the file name only, so a folder name such as .../DST_TRKR_SEED_test/ cannot pick it.
// "streaming", "combined", "seed", "tracks" or "other" (streaming and combined both start from raw hits)
std::string csdebugDstKind(const std::string &path)
{
    const std::string inputDST = path.substr(path.find_last_of('/') + 1);
    if (inputDST.find("DST_STREAMING_EVENT") != std::string::npos) return "streaming";
    if (inputDST.find("DST_COMBINED") != std::string::npos) return "combined";
    if (inputDST.find("DST_TRKR_SEED") != std::string::npos) return "seed";
    if (inputDST.find("DST_TRKR_TRACKS") != std::string::npos) return "tracks";
    return "other";
}

void CheckDstType(const std::string inputPath)
{
    // csdebug: the flags follow csdebugDstKind; "other" changes none
    const std::string kind = csdebugDstKind(inputPath);
    if (kind == "streaming" || kind == "combined")
    {
        DoUnpacking = true;
        DoClustering = true;
        DoSeeding = true;
        DoFitting = true;
    }
    else if (kind == "seed")
    {
        DoUnpacking = false;
        DoClustering = false;
        DoSeeding = false;
        DoFitting = true;
    }
    else if (kind == "tracks")
    {
        DoUnpacking = false;
        DoClustering = false;
        DoSeeding = false;
        DoFitting = false;
    }
    return;
}

// csdebug: true when name ends with suffix (".root" inside a folder name must not count)
bool csdebugEndsWith(const std::string &name, const std::string &suffix)
{
    return name.size() >= suffix.size() && name.compare(name.size() - suffix.size(), suffix.size(), suffix) == 0;
}

// csdebug: an input that can't be opened ends the run before its first event, which would look like a clean run
void csdebugStopUnopened(const std::string &filename)
{
    std::cout << "CSDEBUG_ERROR cannot open the input DST " << filename << std::endl;
    gSystem->Exit(1);
}

// csdebug: true when the name ends in -<run>-<segment>.root, as Fun4AllUtils::GetRunSegment reads it (it takes the last
// two '-' fields of a name; with none it reads past an empty vector): the extension is exactly .root, and the run and
// segment fields hold 1 to 9 digits (more would not fit an int)
bool csdebugRunSegmentNameOk(const std::string &path)
{
    const std::string base = path.substr(path.find_last_of('/') + 1);
    const auto dot = base.rfind('.');
    const std::string stem = dot == std::string::npos ? std::string() : base.substr(0, dot);
    const auto dash2 = stem.rfind('-');
    const auto dash1 = dash2 == std::string::npos || dash2 == 0 ? std::string::npos : stem.rfind('-', dash2 - 1);
    if (dot == std::string::npos || base.substr(dot) != ".root" || dash1 == std::string::npos) return false;
    const std::string run = stem.substr(dash1 + 1, dash2 - dash1 - 1);
    const std::string segment = stem.substr(dash2 + 1);
    return !run.empty() && run.size() <= 9 && run.find_first_not_of("0123456789") == std::string::npos
           && !segment.empty() && segment.size() <= 9 && segment.find_first_not_of("0123456789") == std::string::npos;
}

// csdebug: stops the run for a name csdebugRunSegmentNameOk refuses
void csdebugStopBadName(const std::string &path)
{
    std::cout << "CSDEBUG_ERROR no -<run>-<segment>.root (1 to 9 digits in each field) in the input's name: " << path << std::endl;
    gSystem->Exit(1);
}

std::string GetRunInfo(const std::string &filename)
{
    const std::vector<std::string> runspecies_patterns = {"run2pp", "run3pp", "run3auau", "run3oo"};

    boost::char_separator<char> sep("_");
    // csdebug: the file name only, so a folder such as .../test_run2pp_archive/ cannot pick the species
    const std::string base = filename.substr(filename.find_last_of('/') + 1);
    boost::tokenizer<boost::char_separator<char>> tok(base, sep);

    for (const auto &t : tok)
    {
        for (const auto &pattern : runspecies_patterns)
        {
            if (t == pattern)
            {
                return t;
            }
        }
    }

    std::cout << "Cannot extract run info from filename!" << std::endl;
    return "";
}

// ---- values: edit here (csdebug runtime analyzer) ----
// Absolute paths: the macro runs in its own run folder, so a relative path would not be found.
// The input when none is passed to the macro: a .list of streaming DSTs (DST_STREAMING_EVENT, one detector stream
// per line), so the whole chain runs (unpacking, clustering, seeding, fitting, vertexing, KFParticle).
const std::string csdebugInputList = "/sphenix/user/bmartin/tests/runtime_79513/run79513_seg00000.list";  // run 79513 seg 0, ana561_2025p013_v001, all 63 streams
// The kappa lookup CSV for the momentum rescale (doRescale in HF_selections.C).
const std::string csdebugKappaCsv = "/sphenix/tg/tg01/hf/hjheng/Momentum-Scale-Map/run3pp_ana585_2026p006_v001_run79509to79516_20261206/kappa_lookup.csv";  // ana585 map, runs 79509-79516 (as in cascadeParticle)
const int csdebugKappaFirstRun = 79509;  // the runs the CSV covers: change them with it
const int csdebugKappaLastRun = 79516;   // the runs the CSV covers: change them with it
// ---- end of values ----

void Fun4All_HF(const int nEvents = 500,
                const std::string inputArg = "",  // csdebug: empty = csdebugInputList above
                const std::string outDir = "./",
                const int nSkip = 0,
                const bool convertSeeds = false)
{
    // ---- csdebug: load the canary first; its runtime error proves the checks are active in this run ----
    if (const char *canary = gSystem->Getenv("CSDEBUG_CANARY")) gSystem->Load(canary);
    const std::string inputDST = inputArg.empty() ? csdebugInputList : inputArg;
    // ---- end csdebug ----

    // kfp_check: which KFParticle library is loaded (the check compares it with the build it meant to run)
    std::cout << "KFPCHECK_LIB " << gSystem->GetLibraries("libkfparticle_sphenix", "", false) << std::endl;

    auto se = Fun4AllServer::instance();
    se->Verbosity(1);
    // se->VerbosityDownscale(500);
    auto rc = recoConsts::instance();

    if (csdebugEndsWith(inputDST, ".list"))
    {
        IsListFile = true;
        std::cout << "Input is list file" << std::endl;
    }
    else if (csdebugEndsWith(inputDST, ".root"))
    {
        IsDstFile = true;
        std::cout << "Input is dst file" << std::endl;
    }
    else
    {
        // csdebug: a failure, not exit 0, so the runtime analyzer does not report an empty run as clean
        std::cout << "CSDEBUG_ERROR input \"" << inputDST << "\" is not a .list or .root file: pass an input or set csdebugInputList" << std::endl;
        gSystem->Exit(1);
    }

    int runnumber = std::numeric_limits<int>::quiet_NaN();
    int segment = std::numeric_limits<int>::quiet_NaN();
    std::string runspecies = "";

    if (IsListFile)
    {
        std::ifstream ifs(inputDST);
        std::string filepath;
        std::vector<std::string> dstFiles;
        while (std::getline(ifs, filepath))
        {
            if (!filepath.empty() && filepath.back() == '\r') filepath.pop_back();
            if (!filepath.empty()) dstFiles.push_back(filepath);
        }
        if (dstFiles.empty())
        {
            std::cout << "Input list " << inputDST << " is empty! Exit" << std::endl;
            gSystem->Exit(1);
        }

        // csdebug: GetRunSegment is undefined for a name without -<run>-<segment>, so check every name first
        for (const auto &dstFile : dstFiles)
        {
            if (!csdebugRunSegmentNameOk(dstFile)) csdebugStopBadName(dstFile);
        }

        // csdebug: the setup is read from the first entry only, so every entry must be the same run and kind of DST
        const int firstRun = Fun4AllUtils::GetRunSegment(dstFiles[0]).first;
        const std::string firstKind = csdebugDstKind(dstFiles[0]);
        for (const auto &dstFile : dstFiles)
        {
            const int fileRun = Fun4AllUtils::GetRunSegment(dstFile).first;
            const std::string fileKind = csdebugDstKind(dstFile);
            if (fileRun != firstRun)
            {
                std::cout << "CSDEBUG_ERROR " << dstFile << " is run " << fileRun << ", but the first entry is run " << firstRun << ": one run per list" << std::endl;
                gSystem->Exit(1);
            }
            if (fileKind != firstKind)
            {
                std::cout << "CSDEBUG_ERROR " << dstFile << " is kind \"" << fileKind << "\", but the first entry is kind \"" << firstKind << "\": one kind of DST per list" << std::endl;
                gSystem->Exit(1);
            }
        }

        // Raw-hit DSTs (DST_STREAMING_EVENT): each line is a different detector stream of the same
        // events, so every line gets its own input manager and they run in step (original behaviour).
        // Any other DST type: the lines are different segments of one stream, so a list with more
        // than one line goes into ONE input manager that reads the files one after the other.
        // csdebug: from firstKind, the kind of the file name only, as in CheckDstType
        const bool groupIntoOneManager = dstFiles.size() > 1 && firstKind != "streaming";

        Fun4AllDstInputManager *listin = nullptr;
        int i = 0;
        for (const auto &dstFile : dstFiles)
        {
            std::cout << "Adding DST with filepath: " << dstFile << std::endl;
            if (i == 0)
            {
                std::pair<int, int> runseg = Fun4AllUtils::GetRunSegment(dstFile);
                runnumber = runseg.first;
                segment = runseg.second;
                runspecies = GetRunInfo(dstFile);
                CheckDstType(dstFile);
            }
            if (groupIntoOneManager)
            {
                if (listin == nullptr)
                {
                    listin = new Fun4AllDstInputManager("InputManager");
                    se->registerInputManager(listin);
                }
                // csdebug: opened only during the run, where a missing or unreadable one is skipped; so open it now
                // with ROOT (not an input manager, whose fileopen reads into the server's tree). Not a remote one.
                const std::string located = DBInterface::instance()->location(dstFile);
                if (located.find("://") == std::string::npos)
                {
                    if (gSystem->AccessPathName(located.c_str(), kReadPermission)) csdebugStopUnopened(dstFile);
                    std::unique_ptr<TFile> probe(TFile::Open(located.c_str(), "READ"));
                    const bool readable = probe && !probe->IsZombie();
                    if (!readable) csdebugStopUnopened(dstFile);
                }
                listin->AddFile(dstFile);
            }
            else
            {
                std::string inputname = "InputManager" + std::to_string(i);
                auto *hitsin = new Fun4AllDstInputManager(inputname);
                if (hitsin->fileopen(dstFile) != 0) csdebugStopUnopened(dstFile);  // csdebug
                se->registerInputManager(hitsin);
            }
            i++;
        }
        if (groupIntoOneManager)
        {
            std::cout << "Read " << dstFiles.size() << " DST files through one input manager; run " << runnumber << ", first segment " << segment << std::endl;
        }
    }

    if (IsDstFile)
    {
        if (!csdebugRunSegmentNameOk(inputDST)) csdebugStopBadName(inputDST);  // csdebug
        std::pair<int, int> runseg = Fun4AllUtils::GetRunSegment(inputDST);
        runnumber = runseg.first;
        segment = runseg.second;
        runspecies = GetRunInfo(inputDST);

        CheckDstType(inputDST);

        auto *hitsin = new Fun4AllDstInputManager("InputManager");
        if (hitsin->fileopen(inputDST) != 0) csdebugStopUnopened(inputDST);  // csdebug
        se->registerInputManager(hitsin);
    }

    rc->set_IntFlag("RUNNUMBER", runnumber);
    rc->set_IntFlag("RUNSEGMENT", segment);
    rc->set_uint64Flag("TIMESTAMP", runnumber);

    Enable::CDB = true;
    rc->set_StringFlag("CDB_GLOBALTAG", "newcdbtag");// 2026p002_v001
    rc->set_uint64Flag("TIMESTAMP", runnumber);

    // kfp_check: offline, every CDB lookup is answered from the cached conditions file
    if (const char *conditions = gSystem->Getenv("KFPCHECK_CONDITIONS"))
    {
        CDBInterface::instance()->ReadCalibrationsFromFile(conditions);
        std::cout << "KFPCHECK_CONDITIONS read " << conditions << std::endl;
    }

    std::stringstream nice_runnumber;
    nice_runnumber << std::setw(8) << std::setfill('0') << to_string(runnumber);

    int rounded_up = 100 * (std::ceil((float)(runnumber+0.1) / 100));
    std::stringstream nice_rounded_up;
    nice_rounded_up << std::setw(8) << std::setfill('0') << to_string(rounded_up);

    int rounded_down = 100 * (std::floor((float)(runnumber+0.1) / 100));
    std::stringstream nice_rounded_down;
    nice_rounded_down << std::setw(8) << std::setfill('0') << to_string(rounded_down);

    std::stringstream nice_segment;
    nice_segment << std::setw(5) << std::setfill('0') << to_string(segment);

    std::stringstream nice_skip;
    nice_skip << std::setw(5) << std::setfill('0') << to_string(nSkip);

    if (get_calo_info)
    {
        int ratio_nCalo_over_nTrkr = 100; // number of events per calo DST divided by number of events per tracking DST
        std::stringstream nice_segment_calo;
        nice_segment_calo << std::setw(5) << std::setfill('0') << to_string(segment / ratio_nCalo_over_nTrkr);

        std::string calo_anacdbver = "pro001_pcdb001_v001";
        std::string calo_file = "";
        calo_file = "/sphenix/lustre01/sphnxpro/production/" + runspecies + "/physics/" + calo_anacdbver + "/DST_CALOFITTING/run_" + nice_rounded_down.str() + "_" + nice_rounded_up.str() + "/DST_CALOFITTING_" + runspecies + "_" + calo_anacdbver + "-" + nice_runnumber.str() + "-" + nice_segment_calo.str() + ".root";
        std::cout << "Input calo DST: " << calo_file << std::endl;

        auto hitsincalo = new Fun4AllDstInputManager("CaloInputManager");
        if (hitsincalo->fileopen(calo_file) != 0) csdebugStopUnopened(calo_file);  // csdebug
        se->registerInputManager(hitsincalo);
    }

    std::string geofile = CDBInterface::instance()->getUrl("Tracking_Geometry");

    Fun4AllRunNodeInputManager *ingeo = new Fun4AllRunNodeInputManager("GeoIn");
    ingeo->AddFile(geofile);
    se->registerInputManager(ingeo);

    // set flags
    TRACKING::streaming_mode = true;

    Enable::MVTX_APPLYMISALIGNMENT = true;
    ACTSGEOM::mvtx_applymisalignment = Enable::MVTX_APPLYMISALIGNMENT;

    // distortion calibration mode
    /*
     * set to true to enable residuals in the TPC with
     * TPC clusters not participating to the ACTS track fit
     */
    G4TRACKING::SC_CALIBMODE = false;

    TpcReadoutInit(runnumber);
    // these lines show how to override the drift velocity and time offset values set in TpcReadoutInit
    // G4TPC::tpc_drift_velocity_reco = 0.0073844; // cm/ns
    // TpcClusterZCrossingCorrection::_vdrift = G4TPC::tpc_drift_velocity_reco;
    // G4TPC::tpc_tzero_reco = -5*50;  // ns
    std::cout << " run: " << runnumber << " samples: " << TRACKING::reco_tpc_maxtime_sample << " pre: " << TRACKING::reco_tpc_time_presample << " vdrift: " << G4TPC::tpc_drift_velocity_reco << std::endl;

    G4TPC::REJECT_LASER_EVENTS = true;
    // Flag for running the tpc hit unpacker with zero suppression on
    TRACKING::tpc_zero_supp = true;

    G4TPC::sampa_tzero_bias = 0;

    TRACKING::use_slim_tracks = true;

    G4TPC::ENABLE_MODULE_EDGE_CORRECTIONS = false;

    // to turn on the default static corrections, enable the two lines below
    G4TPC::ENABLE_STATIC_CORRECTIONS = false;
    G4TPC::USE_PHI_AS_RAD_STATIC_CORRECTIONS = false;

    // to turn on the average corrections, enable the three lines below
    // note: these are designed to be used only if static corrections are also applied
    G4TPC::ENABLE_AVERAGE_CORRECTIONS = false;
    G4TPC::USE_PHI_AS_RAD_AVERAGE_CORRECTIONS = false;
    // to use a custom file instead of the database file:
    G4TPC::average_correction_filename = CDBInterface::instance()->getUrl("TPC_LAMINATION_FIT_CORRECTION");

    G4MAGNET::magfield_rescale = 1;
    TrackingInit();

    output_dir = "./"; // Top dir of where the output nTuples will be written
    trailer = "_" + nice_runnumber.str() + "_" + nice_segment.str() + "_" + nice_skip.str() + ".root";

    if (DoUnpacking)
    {
        for (int felix = 0; felix < 6; felix++)
        {
            Mvtx_HitUnpacking(std::to_string(felix));
        }
        for (int server = 0; server < 8; server++)
        {
            Intt_HitUnpacking(std::to_string(server));
        }
        std::ostringstream ebdcname;
        if (runspecies == "run3pp" || runspecies == "run3auau" || runspecies == "run3oo")
        {
            for (int ebdc = 0; ebdc < 24; ebdc++)
            {
                for (int endpoint = 0; endpoint < 2; endpoint++)
                {
                    ebdcname.str("");
                    if (ebdc < 10)
                    {
                        ebdcname << "0";
                    }
                    ebdcname << ebdc << "_" << endpoint;
                    Tpc_HitUnpacking(ebdcname.str());
                }
            }
        }
        if (runspecies == "run2pp")
        {
            for (int ebdc = 0; ebdc < 24; ebdc++)
            {
                ebdcname.str("");
                if (ebdc < 10)
                {
                    ebdcname << "0";
                }
                ebdcname << ebdc;
                Tpc_HitUnpacking(ebdcname.str());
            }
        }
        if (runspecies != "run2pp" && runspecies != "run3pp" && runspecies != "run3auau" && runspecies != "run3oo")
        {
            // csdebug: without a known species no TPC unpacker is registered and the run would look clean
            std::cout << "CSDEBUG_ERROR unknown run species \"" << runspecies << "\" in " << inputDST << ": no TPC unpacking" << std::endl;
            gSystem->Exit(1);
        }

        Micromegas_HitUnpacking();
    }

    if (DoClustering)
    {
        Mvtx_Clustering();

        Intt_Clustering();

        Tpc_LaserEventIdentifying();

        Micromegas_Clustering();

        Reject_Laser_Events();
    }

    if (DoSeeding)
    {
        Tracking_Reco_SiliconSeed_run2pp();

        auto *converter = new TrackSeedTrackMapConverter("SiliconSeedToSvtxTrackMap");
        converter->setTrackSeedName("SiliconTrackSeedContainer");
        converter->setTrackMapName("SiliconSvtxTrackMap");
        converter->setClusterMapName("TRKR_CLUSTER");
        se->registerSubsystem(converter);

        auto *finder_svx = new PHSimpleVertexFinder("SiliconVertexFinder");
        finder_svx->Verbosity(0);
        finder_svx->setDcaCut(0.5);
        finder_svx->setTrackPtCut(0.1);
	finder_svx->setBeamSpotCutX(-0.2, 0.2);
	finder_svx->setBeamSpotCutY(-0.2, 0.2);
	finder_svx->setRequireMVTX(true);
        finder_svx->setNmvtxRequired(2);
	finder_svx->setRequireINTT(true);
	finder_svx->setNinttRequired(1);
        finder_svx->setTrackQualityCut(10000000000.0);
        finder_svx->setOutlierPairCut(0.75);
        finder_svx->setTrackMapName("SiliconSvtxTrackMap");
        finder_svx->setVertexMapName("SiliconSvtxVertexMap");
        se->registerSubsystem(finder_svx);

        se->registerSubsystem(new TpcConditionsReco());
        // Shared drift model for the crossing finder and the polyclusterizer;
        // must be registered after TpcConditionsReco and before the polyseeding modules.
        auto *garfield = new PHGarfield();
        se->registerSubsystem(garfield);

        se->registerSubsystem(new Tpc_ModuleTrackReco());     // makes TPC_MODULETRACKS
        se->registerSubsystem(new Tpc_AssembledTrackReco());  // makes TPC_ASSEMBLEDTRACKS

        auto *crossingFinder = new TpcCrossingFinder();
        crossingFinder->Verbosity(0);
        crossingFinder->setInputNodeName("TPC_ASSEMBLEDTRACKS");
        crossingFinder->setOutputNodeName("TPC_CROSSING_DECISIONS");
        crossingFinder->setVertexMapNodeName("SiliconSvtxVertexMap");  // optional, configurable
        se->registerSubsystem(crossingFinder);

        auto *cluster = new Tpc_PolyClusterizer();  // makes TPC_POLYCLUSTERS
        se->registerSubsystem(cluster);

        se->registerSubsystem(new Tpc_PolyTrackReco());      // makes TPC_POLYTRACKS
        se->registerSubsystem(new Tpc_PolyTrackVertexer());  // makes TPC_POLYTRACKVERTICES

        se->registerSubsystem(new TpcPolyTrackSeedConverter());           // converts TPC_POLYTRACKS to TpcTrackSeed
        se->registerSubsystem(new TpcPolyClusterTrkrClusterConverter());  // converts TPC_POLYCLUSTERS to TRKR_CLUSTER

        Tracking_Reco_TrackMatching_run2pp();

        auto *clusterPruner = new DSTClusterPruning("DSTClusterPruning");
        clusterPruner->pruneAllSeeds();
        se->registerSubsystem(clusterPruner);

        auto convertertpc = new TrackSeedTrackMapConverter("TpcSeedConverter");
        // Default set to full SvtxTrackSeeds. Can be set to
        // SiliconTrackSeedContainer or TpcTrackSeedContainer
        convertertpc->setTrackSeedName("TpcTrackSeedContainer");
        convertertpc->setTrackMapName("TpcSvtxTrackMap");
        convertertpc->setFieldMap(G4MAGNET::magfield_tracking);
        convertertpc->Verbosity(0);
        se->registerSubsystem(convertertpc);

        auto findertpc = new PHSimpleVertexFinder("TpcSimpleVertexFinder");
        findertpc->Verbosity(0);
        findertpc->setDcaCut(0.5);
        findertpc->setTrackPtCut(0.2);
        findertpc->setBeamLineCut(1);
        findertpc->setTrackQualityCut(1000000000);
        // findertpc->setNmvtxRequired(3);
        findertpc->setRequireMVTX(false);
        findertpc->setOutlierPairCut(0.1);
        findertpc->setTrackMapName("TpcSvtxTrackMap");
        findertpc->setVertexMapName("TpcSvtxVertexMap");
        se->registerSubsystem(findertpc);
    }

    if (DoFitting)
    {
        Tracking_Reco_SiTpcTrackMatching_run2pp("TRKR_CLUSTER_SEED");
        Tracking_Reco_TrackFit_run2pp("", "TRKR_CLUSTER_SEED");
        Tracking_Reco_Vertex_run2pp("TRKR_CLUSTER_SEED");
    }

    if (get_calo_info)
    {
        std::cout << "Begin my calo reco" << std::endl;

        Process_Calo_Calib();

        Global_Reco();

        bool doEMcalRadiusCorr = true;
        auto projection = new PHActsTrackProjection("CaloProjection");
        if (doEMcalRadiusCorr)
        {
            projection->setLayerRadius(SvtxTrack::CEMC, cemc_proj_radius);
        }
        se->registerSubsystem(projection);

        //////////////////
        // Clusters
        std::cout << "Building clusters" << std::endl;
        RawClusterBuilderTemplate *ClusterBuilder = new RawClusterBuilderTemplate("EmcRawClusterBuilderTemplate");
        ClusterBuilder->Detector("CEMC");
        ClusterBuilder->set_UseDetailedGeometry(true);
        ClusterBuilder->set_threshold_energy(0.070); // for when using basic calibration
        // csdebug: refuse before the profile path is built: getenv returns null when the variable is not set
        const char *calibrationRoot = getenv("CALIBRATIONROOT");
        if (calibrationRoot == nullptr || calibrationRoot[0] == '\0')
        {
            std::cout << "CSDEBUG_ERROR CALIBRATIONROOT is not set: the calo reco needs its EmcProfile" << std::endl;
            gSystem->Exit(1);
        }
        std::string emc_prof = calibrationRoot;
        emc_prof += "/EmcProfile/CEMCprof_Thresh30MeV.root";
        // ClusterBuilder->set_UseAltZVertex(3); //0: GlobalVertexMap, 1: MbdVertexMap, 2: Nothing, 3: G4TruthInfo
        ClusterBuilder->LoadProfile(emc_prof);
        ClusterBuilder->set_UseTowerInfo(1); // to use towerinfo objects rather than old RawTower
        se->registerSubsystem(ClusterBuilder);
    }

    if (doRescale)
    {
      //std::string momReweightFile = "/sphenix/u/cdean/analysis/NNScaleMap/run" + to_string(runnumber) + "/kappa_lookup.csv";
      // csdebug: the kappa lookup CSV, set in the values block at the top
      const char *kappa = csdebugKappaCsv.c_str();
      if (csdebugKappaCsv.empty() || gSystem->AccessPathName(kappa))
      {
        std::cout << "CSDEBUG_ERROR no kappa_lookup.csv: set csdebugKappaCsv in the values block" << std::endl;
        gSystem->Exit(1);
      }
      // csdebug: the CSV covers only some runs; any other run would get the wrong scale
      if (runnumber < csdebugKappaFirstRun || runnumber > csdebugKappaLastRun)
      {
        std::cout << "CSDEBUG_ERROR run " << runnumber << " is outside " << csdebugKappaFirstRun << "-" << csdebugKappaLastRun << ", the runs csdebugKappaCsv covers: set another csdebugKappaCsv, or doRescale = false" << std::endl;
        gSystem->Exit(1);
      }
      std::string momReweightFile = kappa;

      auto* momScale = new NNScaleMap("NNScaleMap");
      momScale->setUseCDB(false);  // NNScaleMap defaults to CDB lookup; use the fixed local file instead
      momScale->setKappaLookupFile(momReweightFile.c_str());
      momScale->setOutputTrackMapName(momReweightTrackMap.c_str());
      momScale->setScaleCovariance(true);
      se->registerSubsystem(momScale);
    }

    // csdebug: a folder, so "out" works as well as "out/" (HF_selections.C appends names to it)
    output_dir = outDir.empty() || outDir.back() == '/' ? outDir : outDir + "/";

    if (run_pipi_reco) create_hf_directories(pipi_reconstruction_name, pipi_output_dir, pipi_output_reco_file);
    if (run_KK_reco) create_hf_directories(KK_reconstruction_name, KK_output_dir, KK_output_reco_file);
    if (run_ppi_reco) create_hf_directories(ppi_reconstruction_name, ppi_output_dir, ppi_output_reco_file);
    if (run_Kpi_reco) create_hf_directories(Kpi_reconstruction_name, Kpi_output_dir, Kpi_output_reco_file);
    if (run_Kpipi_reco) create_hf_directories(Kpipi_reconstruction_name, Kpipi_output_dir, Kpipi_output_reco_file);
    if (run_KKpi_reco) create_hf_directories(KKpi_reconstruction_name, KKpi_output_dir, KKpi_output_reco_file);
    if (run_pKpi_reco) create_hf_directories(pKpi_reconstruction_name, pKpi_output_dir, pKpi_output_reco_file);
    if (run_Lambdapi_reco) create_hf_directories(Lambdapi_reconstruction_name, Lambdapi_output_dir, Lambdapi_output_reco_file);
    if (run_ee_reco) create_hf_directories(ee_reconstruction_name, ee_output_dir, ee_output_reco_file);

    if (run_pipi_reco || run_KK_reco || run_ppi_reco || run_Kpi_reco || run_Kpipi_reco || run_KKpi_reco || run_pKpi_reco || run_Lambdapi_reco || run_ee_reco) init_kfp_dependencies();

    if (run_pipi_reco) reconstruct_pipi_mass();
    if (run_KK_reco) reconstruct_KK_mass();
    if (run_ppi_reco) reconstruct_ppi_mass();
    if (run_Kpi_reco) reconstruct_Kpi_mass();
    if (run_Kpipi_reco) reconstruct_Kpipi_mass();
    if (run_KKpi_reco) reconstruct_KKpi_mass();
    if (run_pKpi_reco) reconstruct_pKpi_mass();
    if (run_Lambdapi_reco) reconstruct_Lambdapi_mass();
    if (run_ee_reco) reconstruct_ee_mass();

    se->skip(nSkip);
    // csdebug: the status alone can't tell an aborted run: Fun4All sums the inputs' return codes, so two inputs ending
    // in the same pass give -2, the value of ABORTRUN. An input that ends closes itself, so a module aborted the run
    // (ABORTRUN or ABORTPROCESSING) when the status is not 0 and every input is still open. Read before End().
    const int csdebugRunStatus = se->run(nEvents);
    bool csdebugAllInputsOpen = true;
    for (const auto *manager : se->getSyncManager()->GetInputManagers())
    {
        if (!manager->IsOpen()) csdebugAllInputsOpen = false;
    }
    const bool csdebugAborted = csdebugRunStatus != 0 && csdebugAllInputsOpen;
    const int csdebugEndStatus = se->End();  // csdebug: the sum of the modules' End() results
    if (csdebugEndStatus != 0) std::cout << "CSDEBUG_ERROR End() returned " << csdebugEndStatus << std::endl;
    const bool csdebugFailed = csdebugAborted || csdebugEndStatus != 0;
    se->PrintTimer();

    // kfp_check: time in the KFParticle modules' process_event (ms), from Fun4All's per-module timers
    {
        double kfp_ms = 0;
        for (auto it = se->timer_begin(); it != se->timer_end(); ++it)
        {
            const std::string module = it->first.substr(0, it->first.rfind("_TOP"));
            if (dynamic_cast<KFParticle_sPHENIX *>(se->getSubsysReco(module))) kfp_ms += it->second.get_accumulated_time();
        }
        std::cout << "KFPCHECK_KFP_MS " << kfp_ms << std::endl;
    }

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

    // csdebug: an aborted run or a failed End() leaves incomplete ntuples, so none is published; they stay in their processing folders
    if (csdebugAborted)
    {
        std::cout << "The run was aborted, so the KFParticle outputs stay in their processing folders (not published)" << std::endl;
    }
    else if (csdebugEndStatus != 0)
    {
        std::cout << "End() failed, so the KFParticle outputs stay in their processing folders (not published)" << std::endl;
    }
    else
    {
        if (run_pipi_reco) end_kfparticle(pipi_output_reco_file, pipi_output_dir);
        if (run_KK_reco) end_kfparticle(KK_output_reco_file, KK_output_dir);
        if (run_ppi_reco) end_kfparticle(ppi_output_reco_file, ppi_output_dir);
        if (run_Kpi_reco) end_kfparticle(Kpi_output_reco_file, Kpi_output_dir);
        if (run_Kpipi_reco) end_kfparticle(Kpipi_output_reco_file, Kpipi_output_dir);
        if (run_KKpi_reco) end_kfparticle(KKpi_output_reco_file, KKpi_output_dir);
        if (run_pKpi_reco) end_kfparticle(pKpi_output_reco_file, pKpi_output_dir);
        if (run_Lambdapi_reco) end_kfparticle(Lambdapi_output_reco_file, Lambdapi_output_dir);
        if (run_ee_reco) end_kfparticle(ee_output_reco_file, ee_output_dir);
    }

    delete se;

    // kfp_check: peak memory of this job (VmHWM, kB), to size the memory cap
    {
        std::ifstream status("/proc/self/status");
        std::string line;
        while (std::getline(status, line))
            if (line.rfind("VmHWM:", 0) == 0) std::cout << "KFPCHECK_MAXRSS " << line.substr(6) << std::endl;
    }

    std::cout << "Finished" << std::endl;
    gSystem->Exit(csdebugFailed ? 1 : 0);  // csdebug
}
