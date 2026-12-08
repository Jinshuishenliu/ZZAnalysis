# Reco-level MELA probabilities kept for the HIG-25-003 off-shell c6 workflow.
#
# This intentionally does not load the large legacy AC/categorization list from
# RecoProbabilities.py. The c6/template weights are produced by the dedicated
# LHEProbabilities_*_KappaLambda_* fragments as p_Gen_* branches.

import FWCore.ParameterSet.Config as cms

theRecoProbabilities = [
   # Inputs for the HIG-25-003 D_bkg observable.
   "Name:QQB_BKG_MCFM Process:bkgZZ Production:ZZQQB MatrixElement:MCFM",

   # Inputs for the HIG-25-003 gg S/B/I observables.
   "Name:GG_SIG_kappaTopBot_1_ghz1_1_MCFM Process:HSMHiggs Production:ZZGG MatrixElement:MCFM",
   "Name:GG_BKG_MCFM Process:bkgZZ Production:ZZGG MatrixElement:MCFM",
   "Name:GG_BSI_kappaTopBot_1_ghz1_1_MCFM Process:bkgZZ_SMHiggs Production:ZZGG MatrixElement:MCFM",

   # Nominal two-jet probabilities used by categoryHIG25003.
   "Name:JJVBF_SIG_ghv1_1_JHUGen_JECNominal Alias:<Name> Process:HSMHiggs Production:JJVBF MatrixElement:JHUGen Cluster:J2JECNominal DefaultME:-1 Options:AddPConst=1",
   "Name:JJQCD_SIG_ghg2_1_JHUGen_JECNominal Alias:<Name> Process:HSMHiggs Production:JJQCD MatrixElement:JHUGen Cluster:J2JECNominal DefaultME:-1 Options:AddPConst=1",
   "Name:HadZH_SIG_ghz1_1_JHUGen_JECNominal Alias:<Name> Process:HSMHiggs Production:Had_ZH MatrixElement:JHUGen Cluster:J2JECNominal DefaultME:-1 Options:AddPConst=1",
   "Name:HadWH_SIG_ghw1_1_JHUGen_JECNominal Alias:<Name> Process:HSMHiggs Production:Had_WH MatrixElement:JHUGen Cluster:J2JECNominal DefaultME:-1 Options:AddPConst=1",

   # Dijet-mass probabilities used by the hadronic-VH discriminants.
   "Name:HadZH_mavjj_true_JECNominal Process:HSMHiggs Production:Had_ZH MatrixElement:JHUGen Cluster:J2JECNominal DefaultME:-1 isPMaVJJTrue:1",
   "Name:HadWH_mavjj_true_JECNominal Process:HSMHiggs Production:Had_WH MatrixElement:JHUGen Cluster:J2JECNominal DefaultME:-1 isPMaVJJTrue:1",
   "Name:HadZH_mavjj_JECNominal Process:HSMHiggs Production:Had_ZH MatrixElement:JHUGen Cluster:J2JECNominal DefaultME:-1 isPMaVJJ:1",
   "Name:HadWH_mavjj_JECNominal Process:HSMHiggs Production:Had_WH MatrixElement:JHUGen Cluster:J2JECNominal DefaultME:-1 isPMaVJJ:1",
]

probabilityMode = globals().get("HIG25003_RECO_PROBABILITY_MODE", "all")
if probabilityMode not in ("all", "mcfm", "jhugen", "none"):
    raise ValueError("Unknown HIG25003_RECO_PROBABILITY_MODE: " + str(probabilityMode))
if probabilityMode != "all":
    theRecoProbabilities = [
        probability for probability in theRecoProbabilities
        if (probabilityMode == "mcfm" and "MatrixElement:MCFM" in probability)
        or (probabilityMode == "jhugen" and "MatrixElement:JHUGen" in probability)
    ]

from ZZAnalysis.AnalysisStep.hig25003_systematics import JET_SHIFTS, PROFILE, SETTING

systematicProfile = globals().get(SETTING, "")
if systematicProfile:
    if systematicProfile != PROFILE or not IsMC or probabilityMode != "all" or not globals().get("STORE_LHE_RAW_WEIGHTS"):
        raise ValueError("The HIG25003 variation profile requires MC, all reco hypotheses and raw generator weights")
    nominalJetProbabilities = [probability for probability in theRecoProbabilities if "Cluster:J2JECNominal" in probability]
    theRecoProbabilities.extend(probability.replace("JECNominal", shift)
                               for shift, _, _ in JET_SHIFTS for probability in nominalJetProbabilities)

for name in (
             "ZZCand",          "ZZTree",
             "ZLLCand",         "CRZLLTree",
             "ZZCandlooseEle",  "ZZTreelooseEle",
             "ZLLCandlooseEle", "CRZLLTreelooseEle",
             "ZLLCandZ1RSE",    "CRZLLTreeZ1RSE",
             "ZZCandtle",       "ZZTreetle",
             "ZLLCandtle",      "CRZLLTreetle",
            ):
    if hasattr(process, name):
        getattr(process, name).recoProbabilities.extend(theRecoProbabilities)
        if systematicProfile:
            getattr(process, name).storeMELAJetCounts = cms.bool(True)
        if getattr(process, name).type_() == "HZZ4lNtupleMaker":
            getattr(process, name).requirePinnedMELALibrary = cms.bool(True)
