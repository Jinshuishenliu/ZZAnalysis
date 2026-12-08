from __future__ import print_function


PROFILE = "YR4_PROPHECY4F_MH125_PURE_WW_LNULNU_V1"
SOURCE_URL = "https://twiki.cern.ch/twiki/bin/view/LHCPhysics/CERNYellowReportPageBR"
HIGGS_MASS_GEV = 125.
SINGLE_ORDERED_FLAVOUR_BR = .002519
ORDERED_FLAVOUR_CHANNELS = 9
DECAY_BR = ORDERED_FLAVOUR_CHANNELS * SINGLE_ORDERED_FLAVOUR_BR
RELATIVE_BR_UNCERTAINTY = .0218
PRODUCTION_XSEC_PB = .08237
EFFECTIVE_XSEC_PB = PRODUCTION_XSEC_PB * DECAY_BR
EVIDENCE_MANIFEST = "HIG25003_HWW_YR4_NORMALIZATION_20261129.json"


def postprocessing_reference(historical, profile):
    if not profile or profile == "LEGACY_XSDB_20261124":
        return historical
    if profile != PROFILE:
        raise ValueError("Unknown HWW normalization profile: " + str(profile))
    result = dict(historical)
    result.update(xsec_pb=PRODUCTION_XSEC_PB, branching_fraction=DECAY_BR,
                  normalization_profile=PROFILE, normalization_source=EVIDENCE_MANIFEST,
                  normalization_approval_scope="YR4_PURE_WW_FOUR_FERMION_NORMALIZATION_MH125_LEPTON_UNIVERSALITY",
                  branching_fraction_relative_uncertainty=RELATIVE_BR_UNCERTAINTY,
                  source_url=SOURCE_URL, higgs_mass_gev=HIGGS_MASS_GEV,
                  additional_Z_branching_fraction=1., additional_tau_decay_factor=1.,
                  production_integration_error_is_theory_uncertainty=False)
    return result
