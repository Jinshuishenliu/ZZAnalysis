from __future__ import print_function

import math
import os

from ZZAnalysis.AnalysisStep.hig25003_hww_normalization import postprocessing_reference
from ZZAnalysis.AnalysisStep import hig25003_hww_normalization as hww_normalization
from ZZAnalysis.AnalysisStep import hig25003_systematics as systematics


REFERENCE_REVISION = "496d227deb9d873bba717ce69b5fcff749f56e79"
REFERENCE_URL = "https://github.com/CJLST/ZZAnalysis/blob/" + REFERENCE_REVISION + "/AnalysisStep/test/prod/samples_2018UL_MC.csv"
REFERENCES = {
    "ZH_HZZ": dict(
        aliases=("ZH125", "ZH125_HZZ_crossfeed"),
        dataset="/ZH_HToZZ_4LFilter_M125_TuneCP5_13TeV_powheg2-minlo-HZJ_JHUGenV7011_pythia8/RunIISummer20UL18MiniAODv2-106X_upgrade2018_realistic_v16_L1v1-v2/MINIAODSIM",
        xsec_pb=0.7612, branching_fraction=0.000704703501356,
        gen_xsec_pb=0.7612, gen_branching_fraction=0.0006991275831543255,
        filter_efficiency_included=True, upstream_line=187),
    "ttH": dict(
        aliases=("ttH125", "ttH125_crossfeed"),
        dataset="/ttH_HToZZ_4LFilter_M125_TuneCP5_13TeV_powheg2_JHUGenV7011_pythia8/RunIISummer20UL18MiniAODv2-106X_upgrade2018_realistic_v16_L1v1-v2/MINIAODSIM",
        xsec_pb=0.5071, branching_fraction=0.000717679224618,
        gen_xsec_pb=0.5071, gen_branching_fraction=0.0007176792246182684,
        filter_efficiency_included=True, upstream_line=229),
    "ZH_HWW": dict(
        aliases=("ZH125_HWW_crossfeed",),
        dataset="/ZHiggs0PMToWW_M-125_2Lfilter_TuneCP5_13TeV-jhugen727-pythia8/RunIISummer20UL18MiniAODv2-106X_upgrade2018_realistic_v16_L1v1-v1/MINIAODSIM",
        xsec_pb=None, branching_fraction=None),
}


HWW_2018UL_REFERENCE = dict(
    aliases=("ZHWW_HZJ_2L2Nu_Z2L", "ZHWW_HZJ_2L2Nu_Z2L_technical"),
    dataset="/HZJ_HToWWTo2L2Nu_ZTo2L_M-125_TuneCP5_13TeV-powheg-jhugen727-pythia8/RunIISummer20UL18MiniAODv2-106X_upgrade2018_realistic_v16_L1v1-v2/MINIAODSIM",
    xsec_pb=0.08237, branching_fraction=1., filter_efficiency_included=True,
    postprocessing_only=True, require_exact_dataset=True,
    normalization_source="HIG25003_HWW_EFFECTIVE_XSEC_USER_CONFIRMED_20261124.json",
    normalization_approval_scope="USER_CONFIRMED_FULL_PROCESS_EFFECTIVE_XSEC_CONVENTION")


def reference_for_sample(sample, dataset="", normalization_version=None):
    if sample in HWW_2018UL_REFERENCE["aliases"] or dataset == HWW_2018UL_REFERENCE["dataset"]:
        return "ZH_HWW", postprocessing_reference(HWW_2018UL_REFERENCE, normalization_version)
    if normalization_version:
        raise ValueError("HWW normalization profile assigned to another process")
    for component, reference in REFERENCES.items():
        if sample in reference["aliases"] or dataset == reference["dataset"]:
            return component, reference
    return None, None


def component_for_sample(sample, dataset=""):
    return reference_for_sample(sample, dataset)[0]


def positive_number(value, label):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError("%s must be numeric" % label)
    if math.isnan(number) or math.isinf(number) or number <= 0.:
        raise ValueError("%s must be finite and positive" % label)
    return number


def require_reference_value(value, expected, label):
    number = positive_number(value, label)
    if abs(number - expected) > 1e-10 * abs(expected):
        raise ValueError("%s differs from the pinned normalization reference: %.16g != %.16g" % (label, number, expected))


def hww_production_metadata(sample, settings):
    parameters = settings["::variables"]
    if (sample != HWW_2018UL_REFERENCE["aliases"][0] or
            settings.get("dataset") != HWW_2018UL_REFERENCE["dataset"]):
        raise ValueError("New HWW production requires the exact selected UL18 sample/dataset")
    if (parameters.get(systematics.SETTING) != systematics.PROFILE or
            parameters.get("HIG25003_HWW_NORMALIZATION") != hww_normalization.PROFILE or
            parameters.get("STORE_LHE_RAW_WEIGHTS") is not True or
            parameters.get("RUN_HTXS") is not False):
        raise ValueError("HWW rerun requires the explicit systematics/YR4 profiles, raw weights and RUN_HTXS=False")
    for field in ("APPLY_K_NNLOQCD_ZZGG", "APPLY_K_NNLOQCD_ZZQQB", "APPLY_K_NLOEW_ZZQQB", "APPLY_QCD_GGF_UNCERT"):
        if parameters.get(field) != 0:
            raise ValueError("HWW rerun must explicitly disable ZZ/gg K-factors: " + field)
    for value, expected, label in ((settings["crossSection"], hww_normalization.PRODUCTION_XSEC_PB, "crossSection"),
                                    (settings["BR"], 1., "BR"),
                                    (parameters.get("GENXSEC"), hww_normalization.PRODUCTION_XSEC_PB, "GENXSEC"),
                                    (parameters.get("GENBR"), 1., "GENBR")):
        require_reference_value(value, expected, sample + " " + label)
    return dict(source_dataset=HWW_2018UL_REFERENCE["dataset"],
                normalization_version=hww_normalization.PROFILE,
                ntuple_xsec_pb=hww_normalization.PRODUCTION_XSEC_PB,
                postprocessing_decay_br=hww_normalization.DECAY_BR,
                physical_effective_cross_section_pb=hww_normalization.EFFECTIVE_XSEC_PB,
                decay_br_applied_in_ntuple=False, require_hww_lhe=True,
                requires_private_lhe_library=False)


def validate_sample_normalization(sample, settings):
    parameters = settings["::variables"]
    if str(parameters.get("HIG25003_INPUT_VALIDATED", True)).strip().lower() in ("false", "0", "no", "off"):
        raise ValueError("Unapproved sample/normalization cannot be used: " + sample)
    if parameters.get("PD", ""):
        return None
    positive_number(settings["crossSection"], sample + " crossSection")
    positive_number(settings["BR"], sample + " BR")
    component, reference = reference_for_sample(sample, settings.get("dataset", ""))
    if parameters.get("HIG25003_HWW_NORMALIZATION") and component != "ZH_HWW":
        raise ValueError("HWW normalization profile assigned to another process")
    if component is None:
        return None
    if reference.get("postprocessing_only"):
        hww_production_metadata(sample, settings)
        return component
    if reference["xsec_pb"] is None:
        raise ValueError("%s still needs an approved physical cross section and 2L-filter normalization" % component)
    if settings.get("dataset") != reference["dataset"]:
        raise ValueError("Cross-feed sample/dataset mismatch: " + sample)
    require_reference_value(settings["crossSection"], reference["xsec_pb"], sample + " crossSection")
    require_reference_value(settings["BR"], reference["branching_fraction"], sample + " BR (filter already included)")
    require_reference_value(parameters.get("GENXSEC"), reference["gen_xsec_pb"], sample + " GENXSEC")
    require_reference_value(parameters.get("GENBR"), reference["gen_branching_fraction"], sample + " GENBR (generator metadata)")
    return component


def validate_plot_normalizations(rows):
    sample_by_component = {}
    seen_paths = set()
    hww_versions = set()
    for row in rows:
        if row["kind"] != "mc":
            continue
        version = row.get("normalization_version", "")
        component, reference = reference_for_sample(row["sample"], row.get("dataset", ""), version)
        if component == "ZH_HWW":
            hww_versions.add(version or "LEGACY_XSDB_20261124")
            if len(hww_versions) != 1:
                raise ValueError("Do not mix historical and current HWW normalization profiles")
        if component is None:
            if row["process"] == "H cross-feed":
                raise ValueError("Unrecognized cross-feed sample; verify its dataset and normalization: " + row["sample"])
            continue
        if row["process"] != "H cross-feed":
            raise ValueError("Cross-feed sample assigned to the wrong process: " + row["sample"])
        if row.get("component", "").strip() not in ("", component):
            raise ValueError("Conflicting cross-feed component: " + row["sample"])
        if reference["xsec_pb"] is None:
            raise ValueError("No approved 2018 normalization for " + component)
        if (reference.get("require_exact_dataset") or row.get("dataset")) and row.get("dataset") != reference["dataset"]:
            raise ValueError("Cross-feed manifest sample/dataset mismatch: " + row["sample"])
        if str(row.get("kfactor", "none") or "none").strip().lower() not in ("none", "1"):
            raise ValueError("Do not apply a ZZ K-factor to dedicated on-shell cross-feed: " + row["sample"])
        effective_xsec = positive_number(row.get("xsec_pb"), row["sample"] + " xsec_pb")
        effective_xsec *= positive_number(row.get("xsec_scale", "1") or "1", row["sample"] + " xsec_scale")
        require_reference_value(effective_xsec, reference["xsec_pb"] * reference["branching_fraction"],
                                row["sample"] + " effective cross section (filter already included)")
        previous_sample = sample_by_component.setdefault(component, row["sample"])
        if previous_sample != row["sample"]:
            raise ValueError("The same physical cross-feed sample is listed under two aliases: %s, %s" % (previous_sample, row["sample"]))
        for path in row.get("paths", []):
            canonical = os.path.realpath(path)
            if canonical in seen_paths:
                raise ValueError("Duplicate cross-feed ROOT input: " + path)
            seen_paths.add(canonical)
        row["component"] = component
    return sample_by_component
