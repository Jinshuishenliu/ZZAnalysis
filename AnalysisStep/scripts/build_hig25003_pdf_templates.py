from __future__ import print_function

import argparse
import json
import math
import os

import ROOT
ROOT.PyConfig.IgnoreCommandLineOptions = True
from ZZAnalysis.AnalysisStep.hig25003_output_validation import require, validate_root, file_hash
from ZZAnalysis.AnalysisStep.hig25003_systematic_templates import replica_rms
from ZZAnalysis.AnalysisStep.hig25003_template_model import COMPONENT_NAMES, components_from_tree
from plot_hig25003_2018_datamc import kfactor, branch_names


def main():
    parser = argparse.ArgumentParser(description="Build bin-level replica RMS from schema-2 selected MC PDF members; never use event Up/Down summaries")
    parser.add_argument("--input", required=True, action="append")
    parser.add_argument("--output-prefix", required=True)
    weighting = parser.add_mutually_exclusive_group()
    weighting.add_argument("--probability", help="Optional existing reweighting-ratio branch, multiplied once")
    weighting.add_argument("--component", choices=COMPONENT_NAMES, help="Optional diagnostic canonical gg component, not a change of the six-component model")
    parser.add_argument("--kfactor", choices=("none", "qqzz", "ggzz"), default="none")
    parser.add_argument("--bins", type=int, default=26)
    parser.add_argument("--xmin", type=float, default=220.)
    parser.add_argument("--xmax", type=float, default=1000.)
    args = parser.parse_args()
    require(args.bins > 0 and args.xmax > args.xmin and all(not (math.isnan(value) or math.isinf(value))
            for value in (args.xmin, args.xmax)), "Invalid binning")
    require(len(set(os.path.realpath(path) for path in args.input)) == len(args.input), "Duplicate PDF inputs")
    ROOT.gROOT.SetBatch(True)
    expected_ids = None
    central = dict((category, [0.] * args.bins) for category in (-1, 0, 1, 2))
    members = None
    entries = 0
    for path in args.input:
        validate_root(path)
        source = ROOT.TFile.Open(path)
        try:
            tree = source.Get("ZZTree/candTree")
            names = branch_names(tree)
            require(tree.GetBranch("LHERawWeightSchemaVersion"), "Legacy raw central convention is not accepted")
            if args.probability:
                require(tree.GetBranch(args.probability), "Missing probability ratio branch")
            for entry in range(tree.GetEntries()):
                tree.GetEntry(entry)
                require(int(tree.LHEPDFVariationMode) == 1, "Paper replica RMS requires an MC ensemble; Hessian/absent PDFs are not replicas")
                identifiers = tuple(str(value) for value in tree.LHEPDFVariationWeightIDs)
                require(len(identifiers) == 100, "Require the selected 100-member MC ensemble, excluding alpha-s")
                if expected_ids is None:
                    expected_ids = identifiers
                    members = dict((category, [[0.] * args.bins for member in identifiers]) for category in central)
                require(identifiers == expected_ids, "PDF ensemble changed across events/files")
                raw = dict((str(identifier), float(value)) for identifier, value in zip(tree.LHERawWeightIDs, tree.LHERawWeights))
                denominator = float(tree.LHERawPDFCentralWeight)
                require(denominator != 0., "Zero PDF central cannot define replica ratios")
                mass = float(tree.ZZMass)
                if mass <= args.xmin:
                    continue
                index = min(args.bins - 1, int((mass - args.xmin) / (args.xmax - args.xmin) * args.bins))
                weight = float(tree.overallEventWeight) * float(tree.L1prefiringWeight)
                if args.probability:
                    weight *= float(getattr(tree, args.probability))
                if args.component:
                    weight *= components_from_tree(tree)[args.component]
                weight *= kfactor(tree, names, args.kfactor)
                require(not (math.isnan(weight) or math.isinf(weight)), "Non-finite PDF histogram weight")
                for category in (-1, int(tree.EventCat_HIG25003)):
                    central[category][index] += weight
                    for member, identifier in enumerate(identifiers):
                        members[category][member][index] += weight * raw[identifier] / denominator
                entries += 1
        finally:
            source.Close()
    require(entries and members is not None, "No PDF ensemble/selected events")
    require(not os.path.exists(args.output_prefix + ".root") and not os.path.exists(args.output_prefix + ".json"), "Refuse to overwrite PDF outputs")
    directory = os.path.dirname(os.path.abspath(args.output_prefix))
    if not os.path.isdir(directory):
        os.makedirs(directory)
    output = ROOT.TFile(args.output_prefix + ".root", "RECREATE")
    for category in sorted(central):
        mean, sigma = replica_rms(members[category])
        for variation in ("nominal", "pdfUp", "pdfDown", "replicaMean"):
            histogram = ROOT.TH1D("category_%s_%s" % (category, variation), "", args.bins, args.xmin, args.xmax)
            for index, nominal in enumerate(central[category]):
                value = mean[index] if variation == "replicaMean" else nominal
                if variation == "pdfUp": value += sigma[index]
                if variation == "pdfDown": value -= sigma[index]
                histogram.SetBinContent(index + 1, value)
            histogram.Write()
    output.Close()
    with open(args.output_prefix + ".json", "w") as handle:
        json.dump(dict(status="DIAGNOSTIC", scope="Bin-level selected-MC replica RMS only; no luminosity/xsec or final nuisance approval",
                       kfactor=args.kfactor, component=args.component, probability=args.probability,
                       replicas=list(expected_ids), entries=entries, method="sample standard deviation about ensemble mean, N-1; applied about nominal",
                       inputs=[dict(path=os.path.realpath(path), sha256=file_hash(path)) for path in args.input]), handle, indent=2, sort_keys=True)
    print("Wrote " + args.output_prefix + ".root/.json")


if __name__ == "__main__":
    main()
