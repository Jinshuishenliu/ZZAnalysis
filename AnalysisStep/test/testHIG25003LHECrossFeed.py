from __future__ import print_function

import itertools
import imp
import math
import os
import unittest

from ZZAnalysis.AnalysisStep import hig25003_lhe_crossfeed as crossfeed
import hig25003_test_fixtures as fixtures

PLOTTER = imp.load_source("crossfeed_plotter", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                          "../scripts/plot_hig25003_2018_datamc.py"))


class Event(object):
    pass


def event_record(shift=0., identifiers=(11, -11, 13, -13), order=(0, 1, 2, 3)):
    event = Event()
    daughter_values = dict(Pt=[20., 20., 80., 70.], Eta=[0.] * 4,
                           Phi=[0., math.pi, 0., math.pi], Mass=[0.] * 4, Id=list(identifiers))
    associated_values = dict(Pt=[42.5 + shift / 2.] * 2, Eta=[0., 0.], Phi=[0., math.pi],
                             Mass=[0., 0.], Id=[1, -1])
    for field, values in daughter_values.items():
        setattr(event, "LHEDaughter" + field, [values[index] for index in order])
    for field, values in associated_values.items():
        setattr(event, "LHEAssociatedParticle" + field, values)
    return event


class LHECrossFeed(unittest.TestCase):
    def test_reference_topology_and_mass_window(self):
        self.assertEqual(crossfeed.classify_lhe_crossfeed(event_record())["status"], "MATCH")
        for shift in (-0.099, 0.099):
            self.assertEqual(crossfeed.classify_lhe_crossfeed(event_record(shift))["status"], "MATCH")
        for shift in (-0.101, 0.101, 10.):
            self.assertEqual(crossfeed.classify_lhe_crossfeed(event_record(shift))["status"], "NO_MATCH")

    def test_all_lepton_orderings_and_same_flavour_pairings(self):
        for identifiers in ((11, -11, 13, -13), (11, -11, 11, -11), (15, -15, 13, -13)):
            for order in itertools.permutations(range(4)):
                result = crossfeed.classify_lhe_crossfeed(event_record(identifiers=identifiers, order=order))
                self.assertEqual(result["status"], "MATCH")
                self.assertLess(result["min_distance_gev"], 1e-10)

    def test_tiny_signed_lhe_masses_follow_root_four_vector_convention(self):
        event = event_record()
        event.LHEDaughterMass = [-1e-5] * 4
        event.LHEAssociatedParticleMass = [-2e-5] * 2
        self.assertEqual(crossfeed.classify_lhe_crossfeed(event)["status"], "MATCH")
        for index, (identifier, vector) in enumerate(crossfeed.particles(event, "LHEDaughter")):
            reference = fixtures.ROOT.TLorentzVector()
            reference.SetPtEtaPhiM(event.LHEDaughterPt[index], event.LHEDaughterEta[index],
                                  event.LHEDaughterPhi[index], event.LHEDaughterMass[index])
            self.assertAlmostEqual(vector[3], reference.E(), places=12)

    def test_bad_inputs_are_not_silently_kept_or_vetoed(self):
        events = [Event()]
        for field, values in (
                ("LHEDaughterPt", [20.]), ("LHEDaughterId", [11, 11, 13, 13]),
                ("LHEAssociatedParticleId", [21, 21]), ("LHEAssociatedParticleId", [11, -11]),
                ("LHEAssociatedParticlePt", [0., 42.5]),
                ("LHEAssociatedParticleEta", [1e10, 0.]), ("LHEDaughterId", [11.5, -11, 13, -13]),
                ("LHEDaughterMass", [-1., 0., 0., 0.]),
                ("LHEDaughterPt", [float("nan"), 20., 80., 70.])):
            event = event_record()
            setattr(event, field, values)
            events.append(event)
        for event in events:
            result = crossfeed.classify_lhe_crossfeed(event)
            self.assertEqual(result["status"], "UNAVAILABLE")
            with self.assertRaises(ValueError):
                crossfeed.should_veto(result)

    def test_extra_particles_do_not_use_the_first_two_entries(self):
        event = event_record()
        for field in crossfeed.FIELDS:
            values = getattr(event, "LHEAssociatedParticle" + field)
            values.append(values[-1])
        self.assertEqual(crossfeed.classify_lhe_crossfeed(event)["status"], "UNAVAILABLE")

    def test_policy_is_explicit_and_excludes_gg_data_and_crossfeed_samples(self):
        row = dict(kind="mc", process="EW S+B+I", sample="VBFTo2e2muJJ_0PMH125Contin_DataMC",
                   crossfeed_veto=crossfeed.VETO_MODE)
        crossfeed.validate_veto_policy([row])
        crossfeed.validate_veto_policy([dict(row, crossfeed_veto="")])
        for changed in (dict(row, process="gg S+B+I"), dict(row, kind="data"),
                        dict(row, process="H cross-feed"), dict(row, sample="ZH125_HZZ_crossfeed"),
                        dict(row, crossfeed_veto="GenHMass")):
            with self.assertRaises(ValueError):
                crossfeed.validate_veto_policy([changed])
        with self.assertRaises(ValueError):
            crossfeed.validate_veto_policy([row, dict(row, crossfeed_veto="")])
        metadata = dict(sample=row["sample"],
                        input_file="/store/mc/campaign/VBFToHiggs0PMContinToZZTo2e2muJJ_M125_Tune-phantom-pythia8/file.root")
        crossfeed.require_veto_input(metadata, row)
        for changed in (dict(metadata, sample="wrong"), dict(metadata, input_file="file:unknown.root")):
            with self.assertRaises(ValueError):
                crossfeed.require_veto_input(changed, row)

    def test_plot_veto_keeps_generator_denominator_and_reports_removed_event(self):
        helper = fixtures.OutputFixture()
        helper.setUp()
        try:
            row = dict(kind="mc", process="EW S+B+I", sample="VBFTo2e2muJJ_0PMH125Contin_DataMC",
                       crossfeed_veto=crossfeed.VETO_MODE, xsec_pb=0.001, kfactor="none")
            for shift, expected_veto in ((0., 1), (10., 0)):
                event = event_record(shift)
                path = helper.root_fixture(event_mass=250., lhe_particles=event.__dict__)
                helper.write_json("job_provenance.json",
                                  dict(helper.metadata(), sample=row["sample"],
                                       input_file="/store/mc/campaign/VBFToHiggs0PMContinToZZTo2e2muJJ_M125_Tune-phantom-pythia8/file.root"))
                row["paths"] = [path]
                histograms = PLOTTER.all_histograms(26, 220., 1000.)
                reports = []
                PLOTTER.fill_mc([row], histograms, 1., 220., 1000., [], crossfeed_reports=reports)
                self.assertEqual(reports[0]["native_sum_gen_weights"], 10.)
                self.assertEqual(reports[0]["selected_before"], 1)
                self.assertEqual(reports[0]["vetoed"], expected_veto)
                self.assertEqual(reports[0]["kept"], 1 - expected_veto)
                self.assertAlmostEqual(reports[0]["sumw_before"], 0.1)
                self.assertAlmostEqual(histograms["EW S+B+I"][0]["4l"].Integral(), 0.1 * (1 - expected_veto))
            path = helper.root_fixture(event_mass=250.)
            row["paths"] = [path]
            with self.assertRaises(RuntimeError):
                PLOTTER.fill_mc([row], histograms, 1., 220., 1000., [])
        finally:
            helper.tearDown()


if __name__ == "__main__":
    unittest.main()
