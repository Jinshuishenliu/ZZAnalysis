import array
import json
import os
import shutil
import tempfile

import ROOT

from ZZAnalysis.AnalysisStep import hig25003_output_validation as validation


class OutputFixture(object):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="hig25003_root_fixture_")

    def tearDown(self):
        shutil.rmtree(self.directory)

    def write_json(self, name, value):
        path = os.path.join(self.directory, name)
        with open(path, "w") as handle:
            json.dump(value, handle)
        return path

    def root_fixture(self, processed=10, event_mass=None, category=0, missing_probability=None, buggy=0,
                     extra_fields=None, lhe_particles=None):
        ROOT.gROOT.cd()
        path = os.path.join(self.directory, "ZZ4lAnalysis.root")
        output = ROOT.TFile(path, "RECREATE")
        for name in ("ZZTree", "CRZLLTree", "CRZLTree"):
            directory = output.mkdir(name)
            ROOT.SetOwnership(directory, False)
            directory.cd()
            tree = ROOT.TTree("candTree", "")
            ROOT.SetOwnership(tree, False)
            buffers = {}
            fields = ("RunNumber", "LumiNumber", "EventNumber", "Z1Flav", "Z2Flav", "EventCat_HIG25003", "CRflag", "ZZMass",
                      "Z1Mass", "Z2Mass", "nCleanedJetsPt30", "nCleanedJetsPt30BTagged_bTagSF", "overallEventWeight")
            for field in fields + validation.CATEGORY_PROBABILITIES + tuple(sorted(extra_fields or {})):
                if field == missing_probability:
                    continue
                kind = "d" if field.startswith("p_Gen_GG_AN_") else "f"
                buffers[field] = array.array(kind, [0.])
                tree.Branch(field, buffers[field], field + "/" + kind.upper())
            for field in ("LepPt", "LepEta", "LepLepId"):
                buffers[field] = ROOT.std.vector("float")()
                tree.Branch(field, buffers[field])
            for field, values in sorted((lhe_particles or {}).items()):
                buffers[field] = ROOT.std.vector("float")()
                tree.Branch(field, buffers[field])
                for value in values:
                    buffers[field].push_back(value)
            if event_mass is not None:
                values = dict(RunNumber=1, LumiNumber=1, EventNumber=1, Z1Flav=-121, Z2Flav=-121,
                              EventCat_HIG25003=category, CRflag=1, ZZMass=event_mass,
                              Z1Mass=91., Z2Mass=90., overallEventWeight=1.)
                values.update(extra_fields or {})
                for field, value in values.items():
                    buffers[field][0] = value
                for index in range(3 if name == "CRZLTree" else 4):
                    buffers["LepPt"].push_back(30. - index * 5.)
                    buffers["LepEta"].push_back(0.5)
                    buffers["LepLepId"].push_back(11. if index % 2 else -11.)
                tree.Fill()
            tree.Write()
            counter = ROOT.TH1D("Counters", "", 50, 0., 50.)
            ROOT.SetOwnership(counter, False)
            counter.SetBinContent(1, processed)
            counter.SetBinContent(19, buggy)
            counter.GetXaxis().SetBinLabel(19, "gen_BUGGY")
            counter.SetBinContent(40, processed)
            counter.Write()
            output.cd()
        output.Close()
        ROOT.gROOT.cd()
        with open(os.path.join(self.directory, "exitStatus.txt"), "w") as handle:
            handle.write("0\n")
        return path

    def metadata(self):
        return dict(schema_version=1, job="sample_Chunk0", sample="sample", input_file="input.root",
                    first_event=0, event_count=10, input_event_count=10, config_sha256="a" * 64,
                    required_trees=["ZZTree", "CRZLTree", "CRZLLTree"])
