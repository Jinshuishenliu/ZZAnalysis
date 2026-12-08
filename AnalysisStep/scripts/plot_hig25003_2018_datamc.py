#!/usr/bin/env python
from __future__ import print_function

import argparse
import csv
import glob
import json
import math
import os
import re
import sys

import ROOT
ROOT.PyConfig.IgnoreCommandLineOptions = True
from ZZAnalysis.AnalysisStep.hig25003_output_validation import finite, validate_chunk, validate_plot_reports, validate_root
from ZZAnalysis.AnalysisStep.hig25003_pnfs import pnfs_path
from ZZAnalysis.AnalysisStep.hig25003_template_model import six_templates
from ZZAnalysis.AnalysisStep.hig25003_crossfeed import validate_plot_normalizations
from ZZAnalysis.AnalysisStep.hig25003_lhe_crossfeed import BRANCHES as CROSSFEED_BRANCHES
from ZZAnalysis.AnalysisStep.hig25003_lhe_crossfeed import classify_lhe_crossfeed, require_veto_input
from ZZAnalysis.AnalysisStep.hig25003_lhe_crossfeed import should_veto, validate_veto_policy, veto_mode


ROOT.gROOT.SetBatch(True)
ROOT.TH1.SetDefaultSumw2(True)

CATEGORIES = ((0, "Untagged"), (1, "VBFTagged"), (2, "VHTagged"))
FINAL_STATES = ("4e", "4mu", "2e2mu", "2mu2e", "4l")
PROCESS_ORDER = ("qqZZ", "Z+X", "gg S+B+I", "EW S+B+I", "H cross-feed")
GG_SIG_MODE = "lo_sm_from_sig"
GG_SIG_SAMPLE = re.compile(r"^ggTo(2e2mu|2e2tau|2mu2tau|4e|4mu|4tau)_0PMH125_MCFM701$")
GG_LO_BRANCHES = {
    "S": "p_Gen_GG_SIG_kappaTopBot_1_ghz1_1_MCFM",
    "B": "p_Gen_GG_BKG_MCFM",
    "SBI_LO_SM": "p_Gen_GG_BSI_kappaTopBot_1_ghz1_1_MCFM",
}
GG_AN_NAMES = ("T0", "TL", "TL2", "F2", "QF2", "Q2F2", "A0QF", "A0Q2F", "TLQ")
PROCESS_COLORS = {
    "qqZZ": ROOT.kAzure - 9,
    "Z+X": ROOT.kOrange - 2,
    "gg S+B+I": ROOT.kRed + 1,
    "EW S+B+I": ROOT.kGray + 1,
    "H cross-feed": ROOT.kRed - 7,
}


def parse_args():
    parser = argparse.ArgumentParser(
        description="Draw HIG-25-003 2018 m4l Data/MC plots in all three categories."
    )
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--lumi", type=float, default=59.74)
    parser.add_argument("--gg-n3lo-factor", type=float, default=1.10,
                        help="Uniform gg N3LO factor, separate from the stored NNLO/LO spline")
    parser.add_argument("--bins", type=int, default=26)
    parser.add_argument("--xmin", type=float, default=220.0)
    parser.add_argument("--xmax", type=float, default=1000.0)
    parser.add_argument("--label", default="2018UL")
    parser.add_argument("--allow-incomplete", action="store_true")
    parser.add_argument("--validation-report", action="append", default=[])
    return parser.parse_args()


def enabled(value):
    return str(value or "1").strip().lower() not in ("0", "false", "no", "off")


def resolve_paths(value, base_directory):
    resolved = []
    for item in str(value).split(";"):
        item = item.strip()
        if not item:
            continue
        if not os.path.isabs(item):
            item = os.path.join(base_directory, item)
        item = pnfs_path(item)
        matches = sorted(glob.glob(item))
        resolved.extend(matches if matches else [item])
    return resolved


def read_manifest(path):
    rows = []
    base_directory = os.path.dirname(os.path.abspath(path))
    with open(path) as handle:
        reader = csv.DictReader(handle)
        required = set(("sample", "process", "kind", "path"))
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise RuntimeError("Manifest is missing columns: %s" % ", ".join(sorted(missing)))
        for index, row in enumerate(reader, 2):
            if not enabled(row.get("enabled", "1")):
                continue
            row["line"] = index
            row["paths"] = resolve_paths(row["path"], base_directory)
            row["kind"] = row["kind"].strip().lower()
            row["process"] = row["process"].strip()
            row["sample"] = row["sample"].strip()
            if row["kind"] not in ("mc", "data", "zx_hist"):
                raise RuntimeError("Line %d has unsupported kind %s" % (index, row["kind"]))
            rows.append(row)
    if not rows:
        raise RuntimeError("Manifest contains no enabled rows")
    validate_plot_normalizations(rows)
    validate_gg_sources(rows)
    validate_veto_policy(rows)
    return rows


def open_root(path):
    root_file = ROOT.TFile.Open(pnfs_path(path))
    if not root_file or root_file.IsZombie():
        raise RuntimeError("Cannot open ROOT file %s" % path)
    if root_file.TestBit(ROOT.TFile.kRecovered):
        root_file.Close()
        raise RuntimeError("Recovered ROOT file " + path)
    return root_file


def branch_names(tree):
    return set(branch.GetName() for branch in tree.GetListOfBranches())


def make_hist(name, bins, xmin, xmax):
    hist = ROOT.TH1D(name, "", bins, xmin, xmax)
    hist.SetDirectory(0)
    hist.Sumw2()
    hist.SetStats(False)
    return hist


def all_histograms(bins, xmin, xmax):
    histograms = {}
    for process in PROCESS_ORDER + ("Data",):
        histograms[process] = {}
        for category, category_name in CATEGORIES:
            histograms[process][category] = {}
            for final_state in FINAL_STATES:
                name = "h_%s_%s_%s" % (
                    process.replace(" ", "_").replace("+", "p"),
                    category_name,
                    final_state,
                )
                histograms[process][category][final_state] = make_hist(
                    name, bins, xmin, xmax
                )
    return histograms


def final_state(tree):
    z1_flavour = int(tree.Z1Flav)
    z2_flavour = int(tree.Z2Flav)
    if z1_flavour == -121 and z2_flavour == -121:
        return "4e"
    if z1_flavour == -169 and z2_flavour == -169:
        return "4mu"
    if z1_flavour == -121 and z2_flavour == -169:
        return "2e2mu"
    if z1_flavour == -169 and z2_flavour == -121:
        return "2mu2e"
    return None


def selected(tree, names, xmin):
    mass = float(tree.ZZMass)
    if math.isnan(mass) or math.isinf(mass):
        raise RuntimeError("Non-finite selected mass")
    if "ZZsel" in names and int(tree.ZZsel) < 90:
        return False
    if float(tree.ZZMass) <= xmin:
        return False
    return int(tree.EventCat_HIG25003) in (0, 1, 2)


def mass_for_fill(value, xmax):
    return min(float(value), math.nextafter(xmax, -float("inf"))) if hasattr(math, "nextafter") else min(float(value), xmax - 1e-6)


def kfactor(tree, names, mode, gg_n3lo_factor=1.10):
    mode = str(mode or "none").strip().lower()
    if mode in ("", "none", "1"):
        return 1.0
    if mode == "qqzz":
        required = ("KFactor_QCD_qqZZ_M", "KFactor_EW_qqZZ")
        if not all(name in names for name in required):
            raise RuntimeError("qqzz K-factor branches are missing")
        return float(tree.KFactor_QCD_qqZZ_M) * float(tree.KFactor_EW_qqZZ)
    if mode == "ggzz":
        if "KFactor_QCD_ggZZ_Nominal" not in names:
            raise RuntimeError("ggzz K-factor branch is missing")
        return gg_n3lo_factor * float(tree.KFactor_QCD_ggZZ_Nominal)
    raise RuntimeError("Unsupported K-factor mode %s" % mode)


def group_mc_rows(rows):
    grouped = {}
    seen = set()
    signatures = {}
    for row in rows:
        if row["kind"] == "mc":
            for path in row["paths"]:
                canonical = os.path.realpath(path)
                if canonical in seen:
                    raise RuntimeError("Duplicate MC ROOT in normalization groups: " + path)
                seen.add(canonical)
            try:
                effective_xsec = float(row["xsec_pb"]) * float(row.get("xsec_scale") or 1.)
            except (ValueError, TypeError, KeyError):
                raise RuntimeError("Invalid cross section for normalization group " + row["sample"])
            signature = (row["process"], effective_xsec, str(row.get("kfactor") or "none").lower(),
                         row.get("component", ""), gg_reweight_mode(row), row.get("crossfeed_veto", ""),
                         row.get("dataset", ""))
            if signatures.setdefault(row["sample"], signature) != signature:
                raise RuntimeError("Conflicting settings within one sample normalization group: " + row["sample"])
            grouped.setdefault(row["sample"], []).append(row)
    return grouped


def gg_reweight_mode(row):
    return (row.get("gg_reweight") or "").strip()


def validate_gg_sources(rows):
    gg_rows = [row for row in rows if row["kind"] == "mc" and row["process"] == "gg S+B+I"]
    for row in rows:
        mode = gg_reweight_mode(row)
        is_gg = row["kind"] == "mc" and row["process"] == "gg S+B+I"
        is_sig = row["kind"] == "mc" and GG_SIG_SAMPLE.match(row["sample"])
        if mode and (mode != GG_SIG_MODE or not is_gg or not is_sig):
            raise RuntimeError("gg_reweight requires a known 0PM pure gg SIG sample assigned to gg S+B+I")
        if is_sig and not mode:
            raise RuntimeError("Pure gg SIG needs an explicit gg_reweight mode: " + row["sample"])
        if mode and (row.get("kfactor") or "").strip().lower() != "ggzz":
            raise RuntimeError("Pure gg SIG reweighting requires the nominal ggzz K-factor")
    reweighted = any(gg_reweight_mode(row) for row in gg_rows)
    if reweighted and not all(gg_reweight_mode(row) for row in gg_rows):
        raise RuntimeError("Do not stack direct gg and reweighted gg predictions together")
    if reweighted:
        paths = [os.path.realpath(path) for row in rows for path in row["paths"]]
        if len(paths) != len(set(paths)):
            raise RuntimeError("Duplicate ROOT in gg reweighting manifest")
    return reweighted


def gg_ratios(tree):
    values = dict((name, float(getattr(tree, branch))) for name, branch in GG_LO_BRANCHES.items())
    if any(not finite(value) or value < 0. for value in values.values()):
        raise RuntimeError("Invalid GEN MELA ratio for selected event %s" % tree.EventNumber)
    values["I"] = values["SBI_LO_SM"] - values["S"] - values["B"]
    values["Native"] = 1.
    return values


def fill_gg_diagnostics(diagnostics, row, category, tree, ratios, weight, mass, reference):
    values = dict(ratios)
    inputs = dict((name, float(getattr(tree, "p_Gen_GG_AN_%s_MCFM" % name))) for name in GG_AN_NAMES)
    values.update(six_templates(inputs))
    for component, ratio in values.items():
        component_weight = weight * ratio
        if not finite(component_weight) or not finite(component_weight * component_weight):
            raise RuntimeError("Invalid gg template weight for " + component)
        key = (row["sample"], category, component)
        if key not in diagnostics:
            name = "%s_cat%d_%s" % key
            diagnostics[key] = (make_hist(name, reference.GetNbinsX(), reference.GetXaxis().GetXmin(),
                                          reference.GetXaxis().GetXmax()), {})
        histogram, bins = diagnostics[key]
        index = histogram.Fill(mass, component_weight)
        if not 1 <= index <= histogram.GetNbinsX():
            raise RuntimeError("gg template mass outside filled histogram range")
        for scope in (0, int(index)):
            entries, sum_abs, max_abs = bins.get(scope, (0, 0., 0.))
            size = abs(component_weight)
            bins[scope] = (entries + 1, sum_abs + size, max(max_abs, size))


def write_gg_diagnostics(output_dir, diagnostics):
    output = ROOT.TFile.Open(os.path.join(output_dir, "gg_reweight_templates.root"), "RECREATE")
    if not output or output.IsZombie():
        raise RuntimeError("Cannot write gg reweighting templates")
    try:
        with open(os.path.join(output_dir, "gg_reweight_diagnostics.csv"), "w") as handle:
            writer = csv.writer(handle)
            writer.writerow(("sample", "category", "component", "mass_bin", "entries", "sumw",
                             "stat_unc", "sum_abs_w", "neff_signed", "max_abs_fraction"))
            for (sample, category, component), (histogram, bins) in sorted(diagnostics.items()):
                histogram.Write()
                for index, (entries, sum_abs, max_abs) in sorted(bins.items()):
                    value, error = ((histogram.GetBinContent(index), histogram.GetBinError(index))
                                    if index else integral_error(histogram))
                    writer.writerow((sample, category, component, index, entries, value, error, sum_abs,
                                     (value / error) ** 2 if error else 0.,
                                     max_abs / sum_abs if sum_abs else 0.))
    finally:
        output.Close()


def sum_gen_weights(rows):
    total = 0.0
    seen = set()
    for row in rows:
        for path in row["paths"]:
            real_path = os.path.realpath(path)
            if real_path in seen:
                raise RuntimeError("Duplicate ROOT in generator denominator: " + path)
            seen.add(real_path)
            if gg_reweight_mode(row):
                checked = validate_chunk(path, expected={"sample": row["sample"]})
                if checked["provenance"].get("lhe_model") not in ("GG_AN", "GG_AN_TEN"):
                    raise RuntimeError("Pure gg SIG input needs saved GG_AN GEN weights: " + path)
                total += checked["trees"]["ZZTree"]["sum_weights"]
                continue
            validate_root(path)
            root_file = open_root(path)
            counters = root_file.Get("ZZTree/Counters")
            if not counters:
                root_file.Close()
                raise RuntimeError("ZZTree/Counters is missing in %s" % path)
            total += float(counters.GetBinContent(40))
            root_file.Close()
    if total == 0.0:
        raise RuntimeError("Generator sum of weights is zero for sample %s" % rows[0]["sample"])
    declared = [row.get("normalization_sumw", "") for row in rows]
    if any(str(value).strip() for value in declared):
        try:
            values = [float(value) for value in declared]
        except (ValueError, TypeError):
            raise RuntimeError("Incomplete declared common denominator for " + rows[0]["sample"])
        if any(not finite(value) or value == 0. or abs(value - total) > 1e-10 * max(abs(value), abs(total)) for value in values):
            raise RuntimeError("Declared common denominator differs from the complete ROOT group: " + rows[0]["sample"])
    return total


def fill_mc(rows, histograms, lumi, xmin, xmax, summary, gg_n3lo_factor=1.10, gg_diagnostics=None,
            crossfeed_reports=None, denominator_reader=None):
    validate_plot_normalizations(rows)
    validate_gg_sources(rows)
    validate_veto_policy(rows)
    for sample, sample_rows in group_mc_rows(rows).items():
        denominator = (denominator_reader or sum_gen_weights)(sample_rows)
        sample_counts = dict((category, 0) for category, unused in CATEGORIES)
        sample_yields = dict((category, 0.0) for category, unused in CATEGORIES)
        for row in sample_rows:
            if row["process"] not in PROCESS_ORDER:
                raise RuntimeError("Unknown MC process %s" % row["process"])
            try:
                xsec_pb = float(row.get("xsec_pb", ""))
            except ValueError:
                raise RuntimeError("MC sample %s needs numeric xsec_pb" % sample)
            xsec_scale = float(row.get("xsec_scale", "1") or 1.0)
            if any(math.isnan(value) or math.isinf(value) or value <= 0. for value in (xsec_pb, xsec_scale)):
                raise RuntimeError("MC sample %s needs finite positive approved cross section and scale" % sample)
            normalization = lumi * 1000.0 * xsec_pb * xsec_scale / denominator
            reweighted = bool(gg_reweight_mode(row))
            if reweighted and (not finite(denominator) or denominator <= 0.):
                raise RuntimeError("Pure gg SIG needs a positive native generator sum of weights")
            for path in row["paths"]:
                veto_report = None
                if veto_mode(row):
                    verified = validate_chunk(path, expected={"sample": row["sample"]})
                    require_veto_input(verified["provenance"], row)
                    veto_report = dict(path=os.path.realpath(path), sample=row["sample"], mode=veto_mode(row),
                                       native_sum_gen_weights=denominator, selected_before=0, kept=0, vetoed=0,
                                       sumw_before=0., sumw_kept=0., sumw_vetoed=0., vetoed_events=[])
                    if crossfeed_reports is not None:
                        crossfeed_reports.append(veto_report)
                root_file = open_root(path)
                tree = root_file.Get("ZZTree/candTree")
                if not tree:
                    root_file.Close()
                    raise RuntimeError("ZZTree/candTree is missing in %s" % path)
                names = branch_names(tree)
                required = set((
                    "ZZMass", "Z1Flav", "Z2Flav", "EventCat_HIG25003",
                    "overallEventWeight",
                ))
                if reweighted:
                    required.update(GG_LO_BRANCHES.values())
                    required.update(("xsec", "L1prefiringWeight"))
                    if gg_diagnostics is not None:
                        required.update("p_Gen_GG_AN_%s_MCFM" % name for name in GG_AN_NAMES)
                if veto_report is not None:
                    required.update(CROSSFEED_BRANCHES)
                    required.update(("RunNumber", "LumiNumber", "EventNumber"))
                missing = sorted(required - names)
                if missing:
                    root_file.Close()
                    raise RuntimeError("Missing branches in %s: %s" % (path, ", ".join(missing)))
                for entry in range(tree.GetEntries()):
                    tree.GetEntry(entry)
                    if not selected(tree, names, xmin):
                        continue
                    state = final_state(tree)
                    if state is None:
                        continue
                    category = int(tree.EventCat_HIG25003)
                    prefiring = float(tree.L1prefiringWeight) if "L1prefiringWeight" in names else 1.0
                    event_weight = (
                        normalization
                        * float(tree.overallEventWeight)
                        * prefiring
                        * kfactor(tree, names, row.get("kfactor", "none"), gg_n3lo_factor)
                    )
                    value = mass_for_fill(tree.ZZMass, xmax)
                    if reweighted:
                        if not finite(tree.xsec) or abs(float(tree.xsec) / (xsec_pb * xsec_scale) - 1.) > 1e-6:
                            raise RuntimeError("Manifest cross section differs from saved native SIG xsec: " + path)
                        ratios = gg_ratios(tree)
                        if gg_diagnostics is not None:
                            fill_gg_diagnostics(gg_diagnostics, row, category, tree, ratios, event_weight,
                                                value, histograms[row["process"]][category]["4l"])
                        event_weight *= ratios["SBI_LO_SM"]
                    if math.isnan(event_weight) or math.isinf(event_weight):
                        raise RuntimeError("Non-finite event weight in %s" % path)
                    if veto_report is not None:
                        remove = should_veto(classify_lhe_crossfeed(tree))
                        veto_report["selected_before"] += 1
                        veto_report["sumw_before"] += event_weight
                        decision = "vetoed" if remove else "kept"
                        veto_report[decision] += 1
                        veto_report["sumw_" + decision] += event_weight
                        if remove:
                            veto_report["vetoed_events"].append(
                                dict(event_id=[int(getattr(tree, field)) for field in
                                               ("RunNumber", "LumiNumber", "EventNumber")],
                                     category=category, mass=float(tree.ZZMass), weight=event_weight))
                            continue
                    histograms[row["process"]][category][state].Fill(value, event_weight)
                    histograms[row["process"]][category]["4l"].Fill(value, event_weight)
                    sample_counts[category] += 1
                    sample_yields[category] += event_weight
                root_file.Close()
        summary.append((sample, "mc", sum(sample_counts.values()), sample_counts, sample_yields, 0))


def fill_data(rows, histograms, xmin, xmax, summary):
    seen_events = set()
    for row in rows:
        if row["kind"] != "data":
            continue
        sample_counts = dict((category, 0) for category, unused in CATEGORIES)
        duplicates = 0
        for path in row["paths"]:
            validate_root(path)
            root_file = open_root(path)
            tree = root_file.Get("ZZTree/candTree")
            if not tree:
                root_file.Close()
                raise RuntimeError("ZZTree/candTree is missing in %s" % path)
            names = branch_names(tree)
            required = set((
                "RunNumber", "LumiNumber", "EventNumber", "ZZMass",
                "Z1Flav", "Z2Flav", "EventCat_HIG25003",
            ))
            missing = sorted(required - names)
            if missing:
                root_file.Close()
                raise RuntimeError("Missing branches in %s: %s" % (path, ", ".join(missing)))
            for entry in range(tree.GetEntries()):
                tree.GetEntry(entry)
                if not selected(tree, names, xmin):
                    continue
                event_id = (int(tree.RunNumber), int(tree.LumiNumber), int(tree.EventNumber))
                if event_id in seen_events:
                    duplicates += 1
                    continue
                seen_events.add(event_id)
                state = final_state(tree)
                if state is None:
                    continue
                category = int(tree.EventCat_HIG25003)
                value = mass_for_fill(tree.ZZMass, xmax)
                histograms["Data"][category][state].Fill(value)
                histograms["Data"][category]["4l"].Fill(value)
                sample_counts[category] += 1
            root_file.Close()
        summary.append((row["sample"], "data", sum(sample_counts.values()), sample_counts, sample_counts, duplicates))


def add_bin(hist, value, content, error):
    target_bin = hist.FindBin(value)
    if target_bin < 1:
        return
    if target_bin > hist.GetNbinsX():
        target_bin = hist.GetNbinsX()
    old_content = hist.GetBinContent(target_bin)
    old_error = hist.GetBinError(target_bin)
    hist.SetBinContent(target_bin, old_content + content)
    hist.SetBinError(target_bin, math.sqrt(old_error * old_error + error * error))


def fill_zx(rows, histograms, xmin, xmax, summary):
    for row in rows:
        if row["kind"] != "zx_hist":
            continue
        pattern = row.get("hist_pattern", "") or "ZX_nominal_{state}_{category}"
        states = FINAL_STATES if "{state}" in pattern else ("4l",)
        counts = dict((category, 0) for category, unused in CATEGORIES)
        yields = dict((category, 0.0) for category, unused in CATEGORIES)
        for path in row["paths"]:
            root_file = open_root(path)
            for category, category_name in CATEGORIES:
                for state in states:
                    source_name = pattern.format(
                        category=category_name,
                        state=state,
                    )
                    source = root_file.Get(source_name)
                    if not source:
                        root_file.Close()
                        raise RuntimeError(
                            "Missing Z+X histogram %s in %s" % (source_name, path)
                        )
                    destination = histograms["Z+X"][category][state]
                    source_edges = [source.GetBinLowEdge(index) for index in range(1, source.GetNbinsX() + 2)]
                    target_edges = [destination.GetBinLowEdge(index) for index in range(1, destination.GetNbinsX() + 2)]
                    if any(not any(abs(edge - original) <= 1e-7 * max(1., abs(edge)) for original in source_edges)
                           for edge in target_edges):
                        root_file.Close()
                        raise RuntimeError("Z+X rebinning must use source-aligned boundaries; regenerate the source with the target edges")
                    if destination.GetXaxis().GetXmin() < source.GetXaxis().GetXmin() or destination.GetXaxis().GetXmax() > source.GetXaxis().GetXmax():
                        root_file.Close()
                        raise RuntimeError("Z+X source does not cover the displayed mass range")
                    for source_bin in range(1, source.GetNbinsX() + 2):
                        low_edge = source.GetBinLowEdge(source_bin)
                        upper_edge = low_edge + source.GetBinWidth(source_bin)
                        if source_bin <= source.GetNbinsX() and upper_edge <= xmin:
                            continue
                        if low_edge < xmin:
                            raise RuntimeError("Z+X source bin straddles the mass threshold; regenerate histograms with an edge at %g" % xmin)
                        center = source.GetBinCenter(source_bin)
                        add_bin(
                            destination,
                            mass_for_fill(center, xmax),
                            source.GetBinContent(source_bin),
                            source.GetBinError(source_bin),
                        )
                    if state == "4l":
                        counts[category] += int(source.GetEntries())
                        yields[category] += float(
                            source.Integral(
                                source.FindBin(xmin),
                                source.GetNbinsX() + 1,
                            )
                        )
            root_file.Close()
        summary.append((row["sample"], "zx_hist", sum(counts.values()), counts, yields, 0))


def integral_error(hist):
    error = ROOT.Double(0.0)
    value = hist.IntegralAndError(1, hist.GetNbinsX(), error)
    return float(value), float(error)


def write_yields(path, histograms, summary):
    with open(path, "w") as handle:
        writer = csv.writer(handle)
        writer.writerow(("level", "sample_or_process", "kind", "category", "final_state", "entries", "yield", "stat_unc", "duplicates_skipped"))
        for sample, kind, entries, counts, yields, duplicates in summary:
            for category, category_name in CATEGORIES:
                writer.writerow(("sample", sample, kind, category_name, "4l", counts[category], "%.12g" % yields[category], "", duplicates))
        for process in PROCESS_ORDER + ("Data",):
            for category, category_name in CATEGORIES:
                for state in FINAL_STATES:
                    value, error = integral_error(histograms[process][category][state])
                    writer.writerow(("process", process, "", category_name, state, "", "%.12g" % value, "%.12g" % error, ""))


def selected_data_entries(summary):
    return sum(entries for unused_sample, kind, entries, unused_counts, unused_yields, unused_duplicates in summary if kind == "data")


def write_status(path, args, missing_processes, has_data, data_entries):
    incomplete_reasons = sorted(missing_processes)
    if not has_data:
        incomplete_reasons.append("Data input")
    elif data_entries == 0:
        incomplete_reasons.append("nonzero selected Data")
    with open(path, "w") as handle:
        handle.write("manifest=%s\n" % os.path.abspath(args.manifest))
        handle.write("label=%s\n" % args.label)
        handle.write("mc_lumi_fb=%.12g\n" % args.lumi)
        handle.write("gg_n3lo_factor=%.12g\n" % args.gg_n3lo_factor)
        handle.write("mass_range=%.12g,%.12g\n" % (args.xmin, args.xmax))
        handle.write("bins=%d\n" % args.bins)
        handle.write("selected_data_entries=%d\n" % data_entries)
        handle.write("missing_processes=%s\n" % ",".join(sorted(missing_processes)))
        handle.write("status=%s\n" % ("INCOMPLETE" if incomplete_reasons else "COMPLETE"))
        handle.write("incomplete_reasons=%s\n" % ",".join(incomplete_reasons))


def total_mc(histograms, category):
    total = None
    for process in PROCESS_ORDER:
        hist = histograms[process][category]["4l"]
        if total is None:
            total = hist.Clone("total_mc_%d" % category)
            total.SetDirectory(0)
        else:
            total.Add(hist)
    return total


def draw_category(histograms, category, category_name, args, incomplete):
    canvas = ROOT.TCanvas("canvas_%s" % category_name, "", 850, 850)
    top = ROOT.TPad("top_%s" % category_name, "", 0.0, 0.30, 1.0, 1.0)
    ratio_pad = ROOT.TPad("ratio_%s" % category_name, "", 0.0, 0.0, 1.0, 0.30)
    top.SetBottomMargin(0.02)
    top.SetLeftMargin(0.13)
    top.SetRightMargin(0.04)
    ratio_pad.SetTopMargin(0.03)
    ratio_pad.SetBottomMargin(0.34)
    ratio_pad.SetLeftMargin(0.13)
    ratio_pad.SetRightMargin(0.04)
    top.Draw()
    ratio_pad.Draw()

    top.cd()
    stack = ROOT.THStack("stack_%s" % category_name, "")
    legend = ROOT.TLegend(0.58, 0.52, 0.93, 0.88)
    legend.SetBorderSize(0)
    legend.SetFillStyle(0)
    legend.SetTextSize(0.032)
    for process in PROCESS_ORDER:
        hist = histograms[process][category]["4l"]
        hist.SetFillColor(PROCESS_COLORS[process])
        hist.SetLineColor(ROOT.kBlack)
        hist.SetLineWidth(1)
        stack.Add(hist)
        if hist.Integral() != 0.0:
            legend.AddEntry(hist, process, "f")

    data = histograms["Data"][category]["4l"]
    data.SetMarkerStyle(20)
    data.SetMarkerSize(0.9)
    data.SetLineColor(ROOT.kBlack)
    total = total_mc(histograms, category)
    uncertainty = total.Clone("uncertainty_%s" % category_name)
    uncertainty.SetDirectory(0)
    uncertainty.SetFillColor(ROOT.kGray + 2)
    uncertainty.SetFillStyle(3344)
    uncertainty.SetMarkerSize(0)

    stack.Draw("hist")
    stack.GetYaxis().SetTitle("Events")
    stack.GetYaxis().SetTitleOffset(1.25)
    stack.GetXaxis().SetLabelSize(0)
    ymax = max(stack.GetMaximum(), data.GetMaximum())
    stack.SetMaximum(1.45 * ymax if ymax > 0 else 1.0)
    stack.SetMinimum(0.0)
    uncertainty.Draw("E2 same")
    data.Draw("E1 same")
    if data.Integral() > 0:
        legend.AddEntry(data, "Data", "pe")
    legend.AddEntry(uncertainty, "MC stat.", "f")
    legend.Draw()

    cms = ROOT.TLatex()
    cms.SetNDC(True)
    cms.SetTextFont(62)
    cms.SetTextSize(0.050)
    cms.DrawLatex(0.13, 0.93, "CMS")
    cms.SetTextFont(52)
    cms.SetTextSize(0.038)
    cms.DrawLatex(0.225, 0.93, "Private")
    cms.SetTextFont(42)
    cms.SetTextAlign(31)
    cms.SetTextSize(0.035)
    cms.DrawLatex(0.96, 0.93, "%.1f fb^{-1} (13 TeV)" % args.lumi)
    cms.SetTextAlign(13)
    cms.DrawLatex(0.16, 0.84, category_name)
    cms.SetTextSize(0.030)
    cms.DrawLatex(0.16, 0.79, args.label)
    if incomplete:
        cms.SetTextColor(ROOT.kRed + 1)
        cms.SetTextSize(0.027)
        cms.DrawLatex(0.16, 0.745, "INCOMPLETE INPUT PILOT")
        cms.SetTextColor(ROOT.kBlack)

    ratio_pad.cd()
    frame = make_hist("ratio_frame_%s" % category_name, args.bins, args.xmin, args.xmax)
    frame.SetMinimum(0.0)
    frame.SetMaximum(2.0)
    frame.GetXaxis().SetTitle("m_{4l} [GeV]")
    frame.GetYaxis().SetTitle("Data / MC")
    frame.GetXaxis().SetTitleSize(0.12)
    frame.GetXaxis().SetLabelSize(0.10)
    frame.GetYaxis().SetTitleSize(0.10)
    frame.GetYaxis().SetLabelSize(0.09)
    frame.GetYaxis().SetTitleOffset(0.55)
    frame.GetYaxis().SetNdivisions(505)
    frame.Draw("axis")

    ratio = data.Clone("ratio_%s" % category_name)
    ratio.SetDirectory(0)
    ratio_band = total.Clone("ratio_band_%s" % category_name)
    ratio_band.SetDirectory(0)
    for hist_bin in range(1, ratio.GetNbinsX() + 1):
        mc_value = total.GetBinContent(hist_bin)
        mc_error = total.GetBinError(hist_bin)
        data_value = data.GetBinContent(hist_bin)
        data_error = data.GetBinError(hist_bin)
        if mc_value > 0:
            ratio.SetBinContent(hist_bin, data_value / mc_value)
            ratio.SetBinError(hist_bin, data_error / mc_value)
            ratio_band.SetBinContent(hist_bin, 1.0)
            ratio_band.SetBinError(hist_bin, mc_error / mc_value)
        else:
            ratio.SetBinContent(hist_bin, 0.0)
            ratio.SetBinError(hist_bin, 0.0)
            ratio_band.SetBinContent(hist_bin, 0.0)
            ratio_band.SetBinError(hist_bin, 0.0)
    ratio_band.SetFillColor(ROOT.kGray + 2)
    ratio_band.SetFillStyle(3344)
    ratio_band.SetMarkerSize(0)
    if data.Integral() > 0.0:
        ratio_band.Draw("E2 same")
        ratio.Draw("E1 same")
        line = ROOT.TLine(args.xmin, 1.0, args.xmax, 1.0)
        line.SetLineStyle(2)
        line.Draw()
    else:
        line = ROOT.TLine(args.xmin, 1.0, args.xmax, 1.0)
        line.SetLineStyle(2)
        line.Draw()
        notice = ROOT.TLatex()
        notice.SetNDC(True)
        notice.SetTextAlign(22)
        notice.SetTextColor(ROOT.kRed + 1)
        notice.SetTextSize(0.09)
        notice.DrawLatex(0.55, 0.55, "No selected Data events")

    output_base = os.path.join(args.output_dir, "datamc_m4l_%s" % category_name.lower())
    canvas.SaveAs(output_base + ".pdf")
    canvas.SaveAs(output_base + ".png")
    return canvas, stack, legend, total, uncertainty, ratio, ratio_band, frame, line


def write_root(path, histograms):
    output = ROOT.TFile.Open(path, "RECREATE")
    for process in PROCESS_ORDER + ("Data",):
        for category, unused in CATEGORIES:
            for state in FINAL_STATES:
                histograms[process][category][state].Write()
    output.Close()


def main():
    args = parse_args()
    args.output_dir = pnfs_path(args.output_dir)
    if args.bins <= 0 or args.xmax <= args.xmin:
        raise RuntimeError("Invalid mass binning")
    if any(math.isnan(value) or math.isinf(value) for value in (args.xmin, args.xmax, args.lumi)) or args.lumi <= 0.:
        raise RuntimeError("Invalid luminosity or mass range")
    if math.isnan(args.gg_n3lo_factor) or math.isinf(args.gg_n3lo_factor):
        raise RuntimeError("Invalid gg N3LO factor")
    if args.gg_n3lo_factor <= 0:
        raise RuntimeError("gg N3LO factor must be positive")
    rows = read_manifest(args.manifest)
    gg_diagnostics = {} if any(gg_reweight_mode(row) for row in rows) else None
    if gg_diagnostics is not None and not args.allow_incomplete:
        raise RuntimeError("Pure-SIG gg reweighting is diagnostic pending physics acceptance; require --allow-incomplete")
    input_validation_error = None
    try:
        validate_plot_reports(rows, args.validation_report)
    except Exception as error:
        if not args.allow_incomplete:
            raise
        input_validation_error = str(error)
    for row in rows:
        for path in row["paths"]:
            if not os.path.isfile(path):
                raise RuntimeError("Input does not exist: %s" % path)

    present_processes = set(row["process"] for row in rows if row["kind"] in ("mc", "zx_hist"))
    missing_processes = set(PROCESS_ORDER) - present_processes
    has_data = any(row["kind"] == "data" for row in rows)
    if (missing_processes or not has_data) and not args.allow_incomplete:
        missing = sorted(missing_processes)
        if not has_data:
            missing.append("Data")
        raise RuntimeError("Incomplete manifest; missing %s" % ", ".join(missing))

    if not os.path.isdir(args.output_dir):
        os.makedirs(args.output_dir)
    histograms = all_histograms(args.bins, args.xmin, args.xmax)
    summary = []
    crossfeed_reports = []
    fill_mc(rows, histograms, args.lumi, args.xmin, args.xmax, summary, args.gg_n3lo_factor, gg_diagnostics,
            crossfeed_reports)
    if crossfeed_reports:
        with open(os.path.join(args.output_dir, "crossfeed_veto_report.json"), "w") as handle:
            json.dump(dict(status="APPLIED_TO_DECLARED_INPUTS_NOT_FULL_OVERLAP_APPROVAL",
                           hww_normalization_approved=False, counter40_unchanged=True, files=crossfeed_reports),
                      handle, indent=2, sort_keys=True, allow_nan=False)
    if gg_diagnostics is not None:
        if not gg_diagnostics:
            raise RuntimeError("No selected pure-SIG gg events for reweighting diagnostics")
        write_gg_diagnostics(args.output_dir, gg_diagnostics)
    fill_data(rows, histograms, args.xmin, args.xmax, summary)
    fill_zx(rows, histograms, args.xmin, args.xmax, summary)

    data_entries = selected_data_entries(summary)
    if gg_diagnostics is not None:
        missing_processes.add("pure-SIG gg reweighting physics acceptance")
    if input_validation_error:
        missing_processes.add("validated production/provenance: " + input_validation_error)
    incomplete = bool(missing_processes or not has_data or data_entries == 0)
    if data_entries == 0 and not args.allow_incomplete:
        raise RuntimeError("No selected Data events in the requested mass range")

    write_yields(os.path.join(args.output_dir, "yields_by_category_and_process.csv"), histograms, summary)
    write_root(os.path.join(args.output_dir, "histograms.root"), histograms)
    write_status(
        os.path.join(args.output_dir, "plot_status.txt"),
        args,
        missing_processes,
        has_data,
        data_entries,
    )
    objects = []
    for category, category_name in CATEGORIES:
        objects.append(draw_category(histograms, category, category_name, args, incomplete))

    print("manifest=%s" % os.path.abspath(args.manifest))
    print("output_dir=%s" % os.path.abspath(args.output_dir))
    for sample, kind, entries, counts, unused_yields, duplicates in summary:
        print("sample=%s kind=%s entries=%d categories=%s duplicates_skipped=%d" % (
            sample, kind, entries, counts, duplicates
        ))
    if incomplete:
        missing = set(missing_processes)
        if not has_data:
            missing.add("Data input")
        elif data_entries == 0:
            missing.add("nonzero selected Data")
        print("status=INCOMPLETE missing=%s" % ",".join(sorted(missing)))
    else:
        print("status=COMPLETE")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print("ERROR: %s" % error, file=sys.stderr)
        sys.exit(1)
