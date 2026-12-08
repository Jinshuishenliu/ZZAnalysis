from __future__ import print_function

import math


PROFILE = "CJLST_HIG25003_NTUPLE_V1"
FRAGMENT = "RecoProbabilities_HIG25003.py"
SETTING = "HIG25003_NTUPLE_SYSTEMATICS"
JES_SOURCES = ("Abs", "Abs_year", "BBEC1", "BBEC1_year", "EC2", "EC2_year",
               "FlavQCD", "HF", "HF_year", "RelBal", "RelSample_year")
MELA_ORDER = (("JECNominal", "JESUp") + tuple("JESUp_" + source for source in JES_SOURCES) +
              ("JESDn",) + tuple("JESDn_" + source for source in JES_SOURCES) + ("JERUp", "JERDn"))
MELA_INDEX = dict((shift, index) for index, shift in enumerate(MELA_ORDER))
JET_SHIFTS = tuple((name, suffix, vector) for direction, long_direction in (("Up", "Up"), ("Dn", "Down"))
                   for name, suffix, vector in (
                       ("JES" + direction, "_jes" + direction, "JetPt_JES" + long_direction),
                       ("JER" + direction, "_jer" + direction, "JetPt_JER" + long_direction))) + tuple(
    ("JES" + direction + "_" + source, "_jes" + direction + "_" + source, "JetPt_JES" + long_direction + "_" + source)
    for source in JES_SOURCES for direction, long_direction in (("Up", "Up"), ("Dn", "Down")))
PROBABILITIES = ("JJQCD_SIG_ghg2_1_JHUGen", "JJVBF_SIG_ghv1_1_JHUGen",
                 "HadWH_SIG_ghw1_1_JHUGen", "HadZH_SIG_ghz1_1_JHUGen",
                 "HadWH_mavjj", "HadWH_mavjj_true", "HadZH_mavjj", "HadZH_mavjj_true")
TAG = "nCleanedJetsPt30BTagged_bTagSF"
JET_COUNT = "nCleanedJetsPt30"
FOUR_LEPTON = ("ZZTree", "CRZLLTree")
WEIGHT_INPUTS = ("PUWeight", "PUWeight_Up", "PUWeight_Dn", "overallEventWeight", "L1prefiringWeight",
                 "L1prefiringWeightUp", "L1prefiringWeightDn",
                 "LepLepId", "LepSF", "LepSF_Unc", "dataMCWeight", "LHEweight_AsMZ_Up", "LHEweight_AsMZ_Dn",
                 "LHEweight_QCDscale_muR1_muF1", "LHEweight_QCDscale_muR1_muF2", "LHEweight_QCDscale_muR1_muF0p5",
                 "LHEweight_QCDscale_muR2_muF1", "LHEweight_QCDscale_muR2_muF2",
                 "LHEweight_QCDscale_muR0p5_muF1", "LHEweight_QCDscale_muR0p5_muF0p5")


def configure(settings, fragments, enabled=False):
    profile = settings.get(SETTING, "")
    if profile and profile != PROFILE:
        raise ValueError("Unknown HIG25003 ntuple systematics profile: " + str(profile))
    if not (profile or enabled):
        return ""
    if FRAGMENT not in fragments or settings.get("HIG25003_RECO_PROBABILITY_MODE", "all") != "all":
        raise ValueError("The HIG25003 systematics profile requires the full HIG25003 reco fragment")
    if settings.get("PD"):
        if profile:
            raise ValueError("The HIG25003 variation profile applies only to MC; run nominal Data/CR")
        return ""
    settings[SETTING] = PROFILE
    settings["STORE_LHE_RAW_WEIGHTS"] = True
    return PROFILE


def probability_branches(shift):
    return tuple("p_" + name + "_" + shift for name in PROBABILITIES)


def jet_branches():
    return {"JetPt", "JetEta", "JetPhi", "JetMass", "nExtraLep", "ZZMass", "EventCat_HIG25003",
            "HIG25003MELAJetCounts", "HIG25003MELABTagCounts", "HIG25003MELABTagCountUp", "HIG25003MELABTagCountDn",
            TAG, TAG + "Up", TAG + "Dn", JET_COUNT} | set(probability_branches("JECNominal")) | {
        branch for shift, suffix, vector in JET_SHIFTS
        for branch in (JET_COUNT + suffix, TAG + suffix, vector) + probability_branches(shift)}


def require_schema(names, tree_name, raw_branches):
    required = set(WEIGHT_INPUTS) | set(raw_branches)
    if tree_name in FOUR_LEPTON:
        required.update(jet_branches())
    missing = required - set(names)
    if missing:
        raise ValueError("Incomplete " + PROFILE + " in " + tree_name + ": " + ", ".join(sorted(missing)))


def shifted_inputs(event, shift, suffix, vector, check_sr_objects=True):
    if len(event.HIG25003MELAJetCounts) != len(MELA_ORDER) or len(event.HIG25003MELABTagCounts) != len(MELA_ORDER):
        raise ValueError("Missing or incomplete candidate-specific MELA jet counts")
    index = MELA_INDEX[shift]
    jet_count = int(event.HIG25003MELAJetCounts[index])
    btag_count = int(event.HIG25003MELABTagCounts[index])
    if not 0 <= btag_count <= jet_count:
        raise ValueError("Inconsistent candidate jet counts for " + shift)
    if check_sr_objects:
        pts = getattr(event, vector)
        if (len(pts) != len(event.JetPt) or len(event.JetPt) != len(event.JetEta) or
                sum(pt > 30. for pt in pts) != jet_count or
                (jet_count, btag_count) != (int(getattr(event, JET_COUNT + suffix)), int(getattr(event, TAG + suffix)))):
            raise ValueError("Inconsistent SR jet object/count for " + shift)
    probabilities = [float(getattr(event, branch)) for branch in probability_branches(shift)]
    if not all(not math.isnan(value) and not math.isinf(value) for value in probabilities):
        raise ValueError("Nonfinite MELA probability in " + shift)
    if jet_count >= 2 and (min(probabilities) < 0. or probabilities[0] + probabilities[1] <= 0.):
        raise ValueError("Missing or undefined two-jet MELA probability in " + shift)
    if jet_count < 2 and any(value != -1. for value in probabilities):
        raise ValueError("Unexpected two-jet MELA probability below jet threshold in " + shift)
    return jet_count, btag_count, probabilities


def migrated_category(event, classifier, shift, suffix, vector, check_sr_objects=True):
    jet_count, btag_count, probabilities = shifted_inputs(event, shift, suffix, vector, check_sr_objects)
    return classifier(int(event.nExtraLep), jet_count, btag_count, *(probabilities + [float(event.ZZMass)]))
