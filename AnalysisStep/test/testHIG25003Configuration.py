from __future__ import print_function

import copy
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from ZZAnalysis.AnalysisStep.readSampleInfo import readSampleDB
from ZZAnalysis.AnalysisStep import hig25003_crossfeed as crossfeed
from ZZAnalysis.AnalysisStep import hig25003_event_ranges as ranges
from ZZAnalysis.AnalysisStep import hig25003_hww_normalization as hww
from ZZAnalysis.AnalysisStep import hig25003_systematics as systematics
from ZZAnalysis.AnalysisStep import hig25003_source_scan as source_scan
from ZZAnalysis.AnalysisStep import hig25003_template_model as model
from ZZAnalysis.AnalysisStep.hig25003_systematic_templates import replica_rms, scale_envelope


PROD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prod")
CSVS = ("Signal", "Background", "Data", "DataMC_Nominal", "HWW_Systematics", "Supplemental", "ZX")


class ConfigurationTest(unittest.TestCase):
    def test_plot_command_options_are_not_consumed_by_root(self):
        scripts = os.path.abspath(os.path.join(PROD, "../../scripts"))
        for name, option in (("plot_hig25003_2018_datamc.py", "--manifest"),
                             ("build_hig25003_pdf_templates.py", "--output-prefix")):
            output = subprocess.check_output([sys.executable, os.path.join(scripts, name), "--help"])
            self.assertIn(option, output.decode("utf-8"))

    def test_selected_csvs_have_complete_fragments_and_selection(self):
        fragments = os.path.join(PROD, "pyFragments")
        for label in CSVS:
            samples = readSampleDB(os.path.join(PROD, "samples_2018UL_HIG25003_" + label + ".csv"))
            for sample, settings in samples.items():
                if str(settings["execute"]).lower() == "false":
                    continue
                crossfeed.validate_sample_normalization(sample, settings)
                variables = settings["::variables"]
                self.assertEqual(variables["Z1_MASS_MIN"], 12)
                self.assertEqual(variables["M4L_ANALYSIS_MIN"], 220)
                self.assertEqual(variables["JET_MIN_PT"], 20)
                for name in settings["::pyFragments"]:
                    self.assertTrue(os.path.isfile(os.path.join(fragments, name)), name)

    def test_hww_production_keeps_decay_normalization_in_postprocessing(self):
        sample = "ZHWW_HZJ_2L2Nu_Z2L"
        settings = readSampleDB(os.path.join(PROD, "samples_2018UL_HIG25003_HWW_Systematics.csv"))[sample]
        contract = crossfeed.hww_production_metadata(sample, settings)
        self.assertEqual(contract["normalization_version"], hww.PROFILE)
        self.assertFalse(contract["decay_br_applied_in_ntuple"])
        self.assertFalse(contract["requires_private_lhe_library"])
        self.assertAlmostEqual(contract["physical_effective_cross_section_pb"], .00186741027, places=14)
        for field, value in (("BR", hww.DECAY_BR), ("dataset", "wrong")):
            invalid = copy.deepcopy(settings)
            invalid[field] = value
            with self.assertRaises(ValueError):
                crossfeed.validate_sample_normalization(sample, invalid)
        invalid = copy.deepcopy(settings)
        invalid["::variables"][systematics.SETTING] = ""
        with self.assertRaises(ValueError):
            crossfeed.validate_sample_normalization(sample, invalid)

    def test_reference_crossfeed_normalizations(self):
        samples = readSampleDB(os.path.join(PROD, "samples_2018UL_HIG25003_DataMC_Nominal.csv"))
        for sample in ("ZH125_HZZ_crossfeed", "ttH125_crossfeed"):
            self.assertIsNotNone(crossfeed.validate_sample_normalization(sample, samples[sample]))
            invalid = copy.deepcopy(samples[sample])
            invalid["BR"] = 1.
            with self.assertRaises(ValueError):
                crossfeed.validate_sample_normalization(sample, invalid)
        with self.assertRaises(ValueError):
            crossfeed.validate_sample_normalization("ZH125_HWW_crossfeed", samples["ZH125_HWW_crossfeed"])

    def test_postprocessing_rejects_double_decay_br(self):
        row = dict(kind="mc", sample="ZHWW_HZJ_2L2Nu_Z2L", process="H cross-feed", component="ZH_HWW",
                   dataset=crossfeed.HWW_2018UL_REFERENCE["dataset"], paths=[], xsec_pb=.08237,
                   xsec_scale=hww.DECAY_BR, kfactor="none", normalization_version=hww.PROFILE)
        crossfeed.validate_plot_normalizations([row])
        crossfeed.validate_plot_normalizations([dict(row, xsec_pb=hww.EFFECTIVE_XSEC_PB, xsec_scale=1.)])
        for scale in (hww.DECAY_BR**2, 1., 2. * hww.DECAY_BR):
            with self.assertRaises(ValueError):
                crossfeed.validate_plot_normalizations([dict(row, xsec_scale=scale)])

    def test_six_template_polynomial_matches_component_expansion(self):
        combined = dict(T0=16., TL=25., TL2=1., TQ=36., TQ2=4., TLQ=49.)
        signal = dict(T0=4., TL=9., TL2=1., TQ=16., TQ2=4., TLQ=25.)
        components = model.ten_components(combined, signal, 4.)
        for kappa in (-5., 0., 1., 5., 10., 15., 20., 25., 30.):
            self.assertAlmostEqual(model.six_prediction(combined, kappa), model.prediction(components, kappa), places=8)
        self.assertEqual(model.six_prediction(combined, 1.), combined["TLQ"])

    def test_raw_source_fingerprint_and_complete_ranges(self):
        directory = tempfile.mkdtemp(prefix="hig25003_public_source_")
        try:
            path = os.path.join(directory, "run_cfg.py")
            initial = "process.source = cms.Source('PoolSource', fileNames=cms.untracked.vstring('/store/data/a.root'), lumisToProcess=cms.untracked.VLuminosityBlockRange('1:1-1:10'))\n"
            with open(path, "w") as handle:
                handle.write(initial + "process.maxEvents = cms.untracked.PSet(input=cms.untracked.int32(5000))\n")
            original = ranges.source_contract(path)
            with open(path, "a") as handle:
                handle.write("process.source.skipEvents = cms.untracked.uint32(5000)\n")
            shifted = ranges.source_contract(path)
            self.assertEqual(original["source_config_sha256"], shifted["source_config_sha256"])
            self.assertEqual(shifted["first_event"], 5000)
            records = [dict(schema_version=1, input_event_count=7000, first_event=0, event_count=5000),
                       dict(schema_version=1, input_event_count=7000, first_event=5000, event_count=2000)]
            self.assertEqual(ranges.verify_group_coverage(records), 7000)
            with self.assertRaises(ValueError):
                overlapping = dict(records[1], first_event=4000)
                ranges.verify_group_coverage([records[0], overlapping])
        finally:
            shutil.rmtree(directory)

    def test_binned_replica_rms_and_scale_envelope(self):
        mean, sigma = replica_rms([[1., 3.], [3., 1.]])
        self.assertEqual(mean, [2., 2.])
        self.assertAlmostEqual(sigma[0], 2.**.5)
        coordinates = ((.5, .5), (.5, 1.), (1., .5), (1., 2.), (2., 1.), (2., 2.))
        low, high = scale_envelope([2.], dict((coordinate, [1. if index % 2 else 3.]) for index, coordinate in enumerate(coordinates)))
        self.assertEqual((low, high), ([1.], [3.]))

    def test_source_scan_rejects_missing_and_overlapping_identities(self):
        reference = [(1, 1, index) for index in range(12)]
        windows = source_scan.slices(len(reference), 5)
        pieces = [reference[row["first_event"]:row["first_event"] + row["event_count"]] for row in windows]
        self.assertEqual(source_scan.verify_partition(reference, pieces)["events"], 12)
        with self.assertRaises(RuntimeError):
            source_scan.verify_partition(reference, pieces[:-1])
        with self.assertRaises(RuntimeError):
            source_scan.verify_partition(reference, pieces + pieces[-1:])


if __name__ == "__main__":
    unittest.main()
