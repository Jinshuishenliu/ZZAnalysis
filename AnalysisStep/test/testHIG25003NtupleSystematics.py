import imp
import json
import os
import re
import shutil
import tempfile
import types
import unittest

import FWCore.ParameterSet.Config as cms
from ZZAnalysis.AnalysisStep import hig25003_systematics as systematics


HERE = os.path.dirname(os.path.abspath(__file__))
FRAGMENT = os.path.join(HERE, "prod", "pyFragments", systematics.FRAGMENT)


class NtupleSystematicsTest(unittest.TestCase):
    def test_cli_profile_reaches_every_split_chunk_provenance(self):
        batch = imp.load_source("hig25003_profile_split_test", os.path.join(HERE, "../scripts/batch_Condor.py"))
        settings = {"::variables": {}, "::pyFragments": [systematics.FRAGMENT]}
        self.assertEqual(batch.configure_sample_systematics(settings, True), systematics.PROFILE)
        component = type("Component", (object,), dict(name="sample", samplename="sample",
            files=["one.root", "two.root"], variables=settings["::variables"], pyFragments=settings["::pyFragments"]))()
        batch.splitComponents = batch.split([component], 5000, {"one.root": 12000, "two.root": 1000})
        directory = tempfile.mkdtemp(prefix="hig25003_profile_all_chunks_")
        try:
            if hasattr(types, "InstanceType"):
                manager = types.InstanceType(batch.MyBatchManager)
            else:
                manager = batch.MyBatchManager.__new__(batch.MyBatchManager)
            manager.outputDir_ = directory
            manager.eosTransferPath = ""
            manager.prefetchInputs = True
            manager.useEl7Container = True
            manager.runAttempts = 1
            manager.options_ = type("Options", (object,), dict(prefetchCacheDir=""))()
            with open(os.path.join(directory, "samplerun_template_cfg.py"), "w") as handle:
                handle.write("import FWCore.ParameterSet.Config as cms\nprocess = cms.Process('TEST')\n")
                handle.write("process.maxEvents = cms.untracked.PSet(input=cms.untracked.int32(-1))\n")
                handle.write("process.source = cms.Source('PoolSource',\n    fileNames=cms.untracked.vstring('REPLACE_WITH_FILES'),\n)\n")
            self.assertEqual(len(batch.splitComponents), 4)
            for index, chunk in enumerate(batch.splitComponents):
                target = os.path.join(directory, chunk.name)
                os.mkdir(target)
                manager.PrepareJobUserFromTemplate(target, index)
                with open(os.path.join(target, "job_provenance.json")) as handle:
                    metadata = json.load(handle)
                self.assertEqual(metadata.get("ntuple_systematics_profile"), systematics.PROFILE)
                self.assertIs(metadata["require_raw_lhe"], True)
        finally:
            shutil.rmtree(directory)

    def test_profile_is_opt_in_and_mc_only(self):
        variables = {}
        self.assertEqual(systematics.configure(variables, [systematics.FRAGMENT]), "")
        self.assertEqual(systematics.configure({"PD": "EGamma"}, [systematics.FRAGMENT], True), "")
        self.assertEqual(systematics.configure(variables, [systematics.FRAGMENT], True), systematics.PROFILE)
        self.assertIs(variables["STORE_LHE_RAW_WEIGHTS"], True)
        with self.assertRaises(ValueError):
            systematics.configure({}, [], True)
        with self.assertRaises(ValueError):
            systematics.configure({"HIG25003_RECO_PROBABILITY_MODE": "none"}, [systematics.FRAGMENT], True)

    def test_real_fragment_keeps_nominal_and_matches_cjlst_clusters(self):
        def lists(enabled):
            process = cms.Process("SYSTEMATICS")
            for name in ("ZZCand", "ZZTree", "ZLLCand", "CRZLLTree", "CRZLTree"):
                setattr(process, name, cms.EDAnalyzer("HZZ4lNtupleMaker", recoProbabilities=cms.vstring()))
            variables = dict(process=process, IsMC=True)
            systematics.configure(variables, [systematics.FRAGMENT], enabled)
            with open(FRAGMENT) as handle:
                eval(compile(handle.read(), FRAGMENT, "exec"), variables)
            self.assertEqual(list(process.CRZLTree.recoProbabilities), [])
            result = list(process.ZZTree.recoProbabilities)
            for name in ("ZZCand", "ZLLCand", "CRZLLTree"):
                self.assertEqual(list(getattr(process, name).recoProbabilities), result)
            return result
        nominal = lists(False)
        varied = lists(True)
        self.assertEqual(varied[:len(nominal)], nominal)
        self.assertEqual(len(varied), len(nominal) + 26 * 8)
        self.assertEqual(len(set(row.split()[0] for row in varied)), len(varied))
        with open(os.path.join(HERE, "..", "plugins", "ZZCandidateFiller.cc")) as handle:
            code = re.sub(r"//[^\n]*", "", handle.read())
            clusters = {int(index): name for name, index in re.findall(
                r'theCluster->getName\(\)=="J2(\w+)"\s*&& jecnum==(\d+)', code)}
        self.assertEqual(tuple(clusters[index] for index in sorted(clusters)), systematics.MELA_ORDER)

    def test_migration_uses_matching_stored_objects_and_probabilities(self):
        shift, suffix, vector = systematics.JET_SHIFTS[0]
        event = type("Event", (object,), dict(JetPt=[31., 29.], JetEta=[0., 1.], nExtraLep=0, ZZMass=300.))()
        event.HIG25003MELAJetCounts = [2] * len(systematics.MELA_ORDER)
        event.HIG25003MELABTagCounts = [0] * len(systematics.MELA_ORDER)
        setattr(event, vector, [32., 30.5])
        setattr(event, systematics.JET_COUNT + suffix, 2)
        setattr(event, systematics.TAG + suffix, 0)
        for index, name in enumerate(systematics.probability_branches(shift)):
            setattr(event, name, float(index + 1))
        self.assertEqual(systematics.migrated_category(event, lambda extra, jets, *args: jets, shift, suffix, vector), 2)
        setattr(event, systematics.probability_branches(shift)[0], -1.)
        with self.assertRaises(ValueError):
            systematics.shifted_inputs(event, shift, suffix, vector)


if __name__ == "__main__":
    unittest.main()
