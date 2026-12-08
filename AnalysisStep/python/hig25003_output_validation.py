from __future__ import print_function

import hashlib
import json
import math
import numbers
import os
from ZZAnalysis.AnalysisStep.hig25003_pnfs import pnfs_path, storage_realpath
from ZZAnalysis.AnalysisStep.hig25003_event_ranges import (COUNT_FIELDS, count_entries, source_count, validate_config,
                                   validate_range_record, validate_worker_input, validate_preflight_receipt,
                                   verify_count_evidence, verify_group_coverage)

try:
    STRING_TYPES = (basestring,)
except NameError:
    STRING_TYPES = (str,)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def load_json(path):
    with open(pnfs_path(path)) as handle:
        return json.load(handle)


def file_hash(path):
    digest = hashlib.sha256()
    with open(pnfs_path(path), "rb") as handle:
        for block in iter(lambda: handle.read(1048576), b""):
            digest.update(block)
    return digest.hexdigest()


CATEGORY_PROBABILITIES = (
    "p_JJVBF_SIG_ghv1_1_JHUGen_JECNominal", "p_JJQCD_SIG_ghg2_1_JHUGen_JECNominal",
    "p_HadWH_SIG_ghw1_1_JHUGen_JECNominal", "p_HadZH_SIG_ghz1_1_JHUGen_JECNominal",
    "p_HadWH_mavjj_JECNominal", "p_HadWH_mavjj_true_JECNominal",
    "p_HadZH_mavjj_JECNominal", "p_HadZH_mavjj_true_JECNominal")
RAW_INPUT_BRANCHES = (
    "LHERawWeights", "LHERawWeightIDs", "LHERawOriginalWeight", "LHERawPDFCentralWeight",
    "LHERawMemberZeroWeight", "LHEPDFCentralWeightFactor", "LHERawWeightSchemaVersion",
    "LHERawPDFCentralWeightID", "LHERawMemberZeroWeightID", "LHEPDFVariationWeightIDs", "LHEPDFVariationMode",
    "GenPSWeights", "GenPSWeightCount", "PythiaWeightFullAvailable", "GenPDFPresent",
    "GenPDFScale", "GenPDFx1", "GenPDFx2", "GenPDFvalue1", "GenPDFvalue2", "GenPDFid1", "GenPDFid2")


def finite(value):
    return not (math.isnan(value) or math.isinf(value))


def validate_raw_event(tree, names):
    require(all(name in names for name in RAW_INPUT_BRANCHES), "Incomplete versioned raw LHE/PS/PDF schema")
    require(int(tree.LHERawWeightSchemaVersion) == 2, "Ambiguous legacy raw PDF central convention; require schema 2")
    identifiers = [str(value) for value in tree.LHERawWeightIDs]
    weights = list(tree.LHERawWeights)
    require(len(identifiers) == len(weights) and len(set(identifiers)) == len(identifiers), "Invalid raw LHE ID mapping")
    require(all(finite(value) for value in weights), "Non-finite raw LHE weight")
    raw = dict(zip(identifiers, weights))
    for branch, identifier_branch in (("LHERawPDFCentralWeight", "LHERawPDFCentralWeightID"),
                                      ("LHERawMemberZeroWeight", "LHERawMemberZeroWeightID")):
        value = float(getattr(tree, branch))
        identifier = str(getattr(tree, identifier_branch))
        require(finite(value), "Invalid absolute raw central weight")
        if identifier:
            require(identifier in raw and abs(raw[identifier] - value) <= 1e-12 * max(abs(value), 1e-300),
                    "Raw central weight is not the exact value for its selected ID")
        else:
            require(value == float(tree.LHERawOriginalWeight), "Original-weight fallback is not explicit")
    factor = float(tree.LHEPDFCentralWeightFactor)
    require(finite(factor) and finite(float(tree.LHERawOriginalWeight)), "Invalid central factor/original weight")
    member_zero = float(tree.LHERawMemberZeroWeight)
    if member_zero:
        require(abs(factor - float(tree.LHERawPDFCentralWeight) / member_zero) <= 2e-6 * max(abs(factor), 1e-30),
                "Central factor and absolute central weights disagree")
    selected = [str(value) for value in tree.LHEPDFVariationWeightIDs]
    require(len(set(selected)) == len(selected) and all(value in raw for value in selected), "Invalid selected PDF ensemble IDs")
    require(int(tree.LHEPDFVariationMode) in (0, 1, 2, 3), "Unknown PDF ensemble mode")
    require(bool(selected) == (int(tree.LHEPDFVariationMode) != 0), "PDF availability/mode mismatch")
    ps = list(tree.GenPSWeights)
    require(len(ps) == int(tree.GenPSWeightCount) and all(finite(value) for value in ps), "Invalid raw PS weights")
    require(bool(tree.PythiaWeightFullAvailable) == (len(ps) == 46 and bool(ps[0])), "Invalid PS availability flag")
    if tree.GenPDFPresent:
        require(all(finite(float(getattr(tree, field))) for field in
                    ("GenPDFScale", "GenPDFx1", "GenPDFx2", "GenPDFvalue1", "GenPDFvalue2")), "Non-finite generator PDF information")


def validate_event_quality(tree, name, systematics_profile=""):
    names = set(branch.GetName() for branch in tree.GetListOfBranches())
    systematics = None
    if systematics_profile:
        from ZZAnalysis.AnalysisStep import hig25003_systematics
        systematics = hig25003_systematics
        require(systematics_profile == systematics.PROFILE, "Unsupported MC systematics profile")
        systematics.require_schema(names, name, RAW_INPUT_BRANCHES)
    checked_shifts = 0
    available = dict(raw_lhe_entries=0, pdf_replica_entries=0, full_ps_layout_entries=0)
    required = set(("Z1Mass", "LepEta"))
    if name != "CRZLTree":
        required.update(("Z2Mass", "nCleanedJetsPt30", "nCleanedJetsPt30BTagged_bTagSF"))
        required.update(CATEGORY_PROBABILITIES)
    require(required <= names, "Missing event-quality/category inputs in " + name + ": " + str(sorted(required - names)))
    probability_names = [field for field in names if field.startswith(("p_", "pConst_"))]
    weight_names = [field for field in names if field in ("overallEventWeight", "L1prefiringWeight", "dataMCWeight", "PUWeight", "genHEPMCweight")
                    or field.startswith("KFactor_")]
    seen = set()
    for entry in range(tree.GetEntries()):
        require(tree.GetEntry(entry) > 0, "Unreadable ROOT event in " + name)
        key = tuple(int(getattr(tree, field)) for field in ("RunNumber", "LumiNumber", "EventNumber"))
        if name == "ZZTree":
            require(key not in seen, "Duplicate SR event within chunk")
            seen.add(key)
        count = 3 if name == "CRZLTree" else 4
        require(all(len(getattr(tree, field)) == count for field in ("LepPt", "LepEta", "LepLepId")), "Wrong lepton-vector length")
        for pt, eta, flavour in zip(tree.LepPt, tree.LepEta, tree.LepLepId):
            require(finite(pt) and finite(eta) and pt > 0. and abs(int(flavour)) in (11, 13), "Invalid selected lepton")
        require(finite(float(tree.Z1Mass)) and 12. - 1e-4 <= tree.Z1Mass <= 120. + 1e-4, "Invalid Z1 mass")
        if name != "CRZLTree":
            require(finite(float(tree.Z2Mass)) and 12. - 1e-4 <= tree.Z2Mass <= 120. + 1e-4, "Invalid Z2 mass")
            require(finite(float(tree.ZZMass)) and tree.ZZMass > (220. if name == "ZZTree" else 70.), "Invalid selected mass")
            require(float(tree.EventCat_HIG25003) in (0., 1., 2.), "Invalid HIG category")
            require(tree.nCleanedJetsPt30 >= 0 and 0 <= tree.nCleanedJetsPt30BTagged_bTagSF <= tree.nCleanedJetsPt30,
                    "Invalid nominal jet counts")
            flavours = (int(tree.Z1Flav), int(tree.Z2Flav))
            require(flavours[0] in (-121, -169) and abs(flavours[1]) in (121, 169)
                    and (name != "ZZTree" or flavours[1] < 0), "Invalid dilepton flavours")
            if name == "CRZLLTree":
                require(int(tree.CRflag) != 0, "Empty CR selection flag")
            if tree.nCleanedJetsPt30 >= 2:
                require(all(float(getattr(tree, field)) >= 0. for field in CATEGORY_PROBABILITIES), "Missing/default category probabilities")
                require(float(getattr(tree, CATEGORY_PROBABILITIES[0])) + float(getattr(tree, CATEGORY_PROBABILITIES[1])) > 0.,
                        "Undefined VBF category discriminant")
        require(all(finite(float(getattr(tree, field))) for field in probability_names + weight_names), "Non-finite event weight/probability")
        if "LHERawWeightSchemaVersion" in names:
            validate_raw_event(tree, names)
        if systematics:
            available["raw_lhe_entries"] += bool(len(tree.LHERawWeightIDs))
            available["pdf_replica_entries"] += int(tree.LHEPDFVariationMode) == 1 and len(tree.LHEPDFVariationWeightIDs) == 100
            available["full_ps_layout_entries"] += bool(tree.PythiaWeightFullAvailable)
        if systematics and name in systematics.FOUR_LEPTON:
            is_sr = name == "ZZTree"
            njet, _, _ = systematics.shifted_inputs(tree, "JECNominal", "", "JetPt", is_sr)
            for direction in ("Up", "Dn"):
                tagged = int(getattr(tree, "HIG25003MELABTagCount" + direction))
                require(0 <= tagged <= njet, "Inconsistent candidate b-tag variation")
                if is_sr:
                    require(tagged == getattr(tree, systematics.TAG + direction), "SR b-tag variation differs from MELA inputs")
            for shift, suffix, vector in systematics.JET_SHIFTS:
                systematics.shifted_inputs(tree, shift, suffix, vector, is_sr)
            checked_shifts += 1
    quality = dict(entries_scanned=int(tree.GetEntries()), quality_schema_version=2)
    if systematics:
        quality["generator_availability"] = available
    if systematics and name in systematics.FOUR_LEPTON:
        quality["stored_jet_mela_entries_checked"] = checked_shifts
    return quality


def validate_hww_event(event):
    raw = dict(zip([str(value) for value in event.LHERawWeightIDs], event.LHERawWeights))
    require(len(raw) == 1284 and "1601" in raw and "1602" in raw, "Incomplete selected HWW LHE layout")
    require(str(event.LHERawMemberZeroWeightID) == "1001" and
            str(event.LHERawPDFCentralWeightID) == "1500", "Wrong HWW native/target PDF convention")
    require(float(event.LHERawMemberZeroWeight) == raw["1001"] and
            float(event.LHERawPDFCentralWeight) == raw["1500"], "HWW absolute central weights changed")
    require([str(value) for value in event.LHEPDFVariationWeightIDs] ==
            [str(identifier) for identifier in range(1501, 1601)] and
            int(event.LHEPDFVariationMode) == 1, "Wrong HWW replica ensemble")


def counter_event_counts(counter, path, expected_events=None, is_data=False):
    valid = float(counter.GetBinContent(1))
    buggy = float(counter.GetBinContent(19))
    sum_weights = float(counter.GetBinContent(40))
    require(all(finite(value) for value in (valid, buggy, sum_weights)), "Non-finite counters: " + path)
    require(all(value >= 0 and value == int(value) for value in (valid, buggy)), "Invalid generated-event counters: " + path)
    require(not buggy or str(counter.GetXaxis().GetBinLabel(19)) == "gen_BUGGY", "Unknown rejected-generator counter: " + path)
    require(not is_data or buggy == 0, "Data cannot contain rejected-generator events: " + path)
    processed = valid + buggy
    require(processed > 0, "Invalid processed-event count: " + path)
    if expected_events is not None:
        require(processed == expected_events, "Processed events disagree with the assigned range: " + path)
    return dict(processed_events=int(processed), valid_generated_events=int(valid), buggy_generated_events=int(buggy),
                sum_weights=sum_weights, counter_contract_version=2)


def validate_root(path, expected_events=None, required_trees=("ZZTree",), is_data=False, systematics_profile=""):
    import ROOT
    path = pnfs_path(path)
    source = ROOT.TFile.Open(path)
    require(source and not source.IsZombie(), "Invalid ROOT: " + path)
    try:
        require(not source.TestBit(ROOT.TFile.kRecovered), "Recovered ROOT: " + path)
        result = dict(path=os.path.realpath(path), trees={})
        for name in required_trees:
            name = str(name)
            tree = source.Get(name + "/candTree")
            counter = source.Get(name + "/Counters")
            require(tree and tree.InheritsFrom("TTree") and counter and counter.GetNbinsX() >= 40,
                    "Missing tree/Counters for %s in %s" % (name, path))
            required = ("RunNumber", "LumiNumber", "EventNumber", "LepPt", "LepLepId")
            if name != "CRZLTree":
                required += ("ZZMass", "Z1Flav", "Z2Flav", "EventCat_HIG25003")
            if name == "CRZLLTree":
                required += ("CRflag",)
            missing = [branch for branch in required if not tree.GetBranch(branch)]
            require(not missing, "Missing branches %s in %s/%s" % (missing, path, name))
            counts = counter_event_counts(counter, path, expected_events, is_data)
            require(not (systematics_profile and is_data), "MC systematics profile assigned to Data")
            quality = validate_event_quality(tree, name, systematics_profile)
            result["trees"][name] = dict(counts, entries=int(tree.GetEntries()), event_quality=quality)
        result["quality_schema_version"] = 2
        return result
    finally:
        source.Close()


def validate_chunk(path, expected=None, required_trees=("ZZTree",), require_provenance=True, verify_worker=False, verify_hash=False,
                   submitted_config=None):
    path = pnfs_path(path)
    directory = os.path.dirname(path)
    metadata_path = os.path.join(directory, "job_provenance.json")
    metadata = load_json(metadata_path) if os.path.isfile(metadata_path) else None
    require(metadata is not None or not require_provenance, "Missing job provenance: " + directory)
    if metadata is not None:
        validate_range_record(metadata)
        if metadata["schema_version"] == 2:
            verify_count_evidence(metadata["input_file"], metadata)
            if submitted_config is not None:
                validate_config(metadata, submitted_config)
        for field in ("job", "sample", "input_file", "first_event", "event_count", "config_sha256"):
            require(field in metadata, "Missing provenance field " + field)
        for field in ("first_event", "event_count"):
            require(isinstance(metadata[field], numbers.Integral) and not isinstance(metadata[field], bool)
                    and metadata[field] >= (1 if field == "event_count" else 0), "Invalid provenance " + field)
        if metadata["sample"].startswith("ZHWW_HZJ_2L2Nu_Z2L") and metadata.get("ntuple_systematics_profile"):
            require(metadata.get("require_hww_lhe") is True and metadata.get("require_raw_lhe") is True,
                    "HWW systematics production cannot omit the HWW raw-weight contract")
        if expected:
            for field, value in expected.items():
                require(field in metadata and metadata[field] == value, "Provenance mismatch for %s: %s" % (field, path))
        required_trees = tuple(sorted(set(required_trees) | set(metadata.get("required_trees", []))))
    is_data = bool(metadata and (metadata.get("is_data") or metadata.get("input_file", "").startswith("/store/data/")))
    result = validate_root(path, metadata["event_count"] if metadata else None, required_trees, is_data,
                           metadata.get("ntuple_systematics_profile", "") if metadata else "")
    result["provenance"] = metadata
    if verify_worker:
        worker = load_json(os.path.join(directory, "output_validation.json"))
        require(worker.get("status") == "COMPLETE" and worker.get("provenance") == metadata,
                "Missing or stale worker validation: " + path)
        if metadata["schema_version"] == 2:
            require(worker.get("prefetched_input_checksum_verified") is True, "Missing schema 2 worker input attestation")
            receipt = load_json(os.path.join(directory, "source_preflight.json"))
            validate_preflight_receipt(metadata_path, receipt)
            require(worker.get("source_preflight") == receipt, "Worker/preflight receipt mismatch")
        if verify_hash:
            require(worker.get("sha256") == file_hash(path), "ROOT changed after worker validation: " + path)
    if metadata and (metadata.get("require_raw_lhe") or metadata.get("require_pinned_mela")
                     or metadata.get("lhe_model") in ("GG_AN", "GG_AN_TEN")):
        import ROOT
        source = ROOT.TFile.Open(path)
        try:
            tree = source.Get("ZZTree/candTree")
            if metadata.get("require_pinned_mela"):
                pinned = source.Get("ZZTree/HIG25003LoadedMELALibrary")
                expected_library = next((library for library in metadata.get("runtime_libraries", {})
                                         if library.endswith("/libJHUGenMELAMELA.so")), None)
                require(pinned and expected_library and os.path.samefile(str(pinned.GetTitle()), expected_library),
                        "Missing/wrong in-process loaded MELA attestation: " + path)
                result["loaded_mela_library"] = str(pinned.GetTitle())
            if metadata.get("require_raw_lhe"):
                require(all(tree.GetBranch(name) for name in RAW_INPUT_BRANCHES), "Raw schema 2 LHE/PS/PDF inputs were not saved: " + path)
            if metadata.get("require_hww_lhe"):
                from ZZAnalysis.AnalysisStep.hig25003_crossfeed import hww_production_metadata
                from ZZAnalysis.AnalysisStep import hig25003_systematics as systematics
                parameters = dict(HIG25003_HWW_NORMALIZATION=metadata.get("normalization_version"),
                                  STORE_LHE_RAW_WEIGHTS=True, RUN_HTXS=False,
                                  APPLY_K_NNLOQCD_ZZGG=0, APPLY_K_NNLOQCD_ZZQQB=False,
                                  APPLY_K_NLOEW_ZZQQB=False, APPLY_QCD_GGF_UNCERT=False)
                parameters[systematics.SETTING] = metadata.get("ntuple_systematics_profile")
                contract = hww_production_metadata(metadata["sample"], dict(
                    dataset=metadata.get("source_dataset"), crossSection=metadata.get("ntuple_xsec_pb"), BR=1.,
                    **{"::variables": dict(parameters, GENXSEC=metadata.get("ntuple_xsec_pb"), GENBR=1.)}))
                require(all(metadata.get(field) == value for field, value in contract.items()), "HWW normalization contract differs")
                result["hww_lhe_entries_checked"] = {}
                for name in required_trees:
                    name = str(name)
                    selected = source.Get(name + "/candTree")
                    require(selected and selected.InheritsFrom("TTree"), "Missing HWW selected tree: " + name)
                    for event in selected:
                        validate_hww_event(event)
                    result["hww_lhe_entries_checked"][name] = int(selected.GetEntries())
            if metadata.get("require_gg_auxiliaries") or metadata.get("lhe_model") == "GG_AN_TEN":
                raw_names = ("T0", "TL", "TL2", "F2", "QF2", "Q2F2", "A0QF", "A0Q2F", "TLQ")
                required_ten = ["p_Gen_GG_AN_MU_SIG_" + name + "_MCFM" for name in raw_names] + ["p_Gen_GG_AN_MU_BKG_MCFM"]
                for branch in required_ten:
                    leaf = tree.GetLeaf(branch)
                    require(leaf and leaf.GetTypeName() == "Double_t", "Missing double ten-component source: " + branch)
            if metadata.get("lhe_model") == "GG_AN":
                names = ("T0", "TL", "TL2", "F2", "QF2", "Q2F2", "A0QF", "A0Q2F", "TLQ")
                for name in names:
                    leaf = tree.GetLeaf("p_Gen_GG_AN_" + name + "_MCFM")
                    require(leaf and leaf.GetTypeName() == "Double_t", "GG_AN requires double-precision source branches: " + path)
        finally:
            source.Close()
    return result


def validate_ranges(production_dir):
    try:
        return validate_range_manifest(production_dir)
    except ValueError as error:
        raise RuntimeError(str(error))


def validate_range_manifest(production_dir):
    ranges = load_json(os.path.join(production_dir, "event_ranges.json"))
    counts = load_json(os.path.join(production_dir, "event_counts.json"))
    require(isinstance(ranges, list) and ranges and isinstance(counts, dict), "Missing verified range/count manifest")
    entries = count_entries(counts)
    jobs = set()
    grouped = {}
    for item in ranges:
        require(isinstance(item.get("config_sha256"), STRING_TYPES) and len(item["config_sha256"]) == 64,
                "Range manifest has not been finalized with configuration hashes")
        require(item["job"] not in jobs, "Duplicate job in event ranges")
        jobs.add(item["job"])
        require(item["input_file"] in entries, "Missing verified input count")
        for field in ("first_event", "event_count"):
            require(isinstance(item[field], numbers.Integral) and not isinstance(item[field], bool)
                    and item[field] >= (1 if field == "event_count" else 0), "Invalid event range")
        grouped.setdefault((item["sample"], item["input_file"]), []).append(item)
    for (sample, filename), items in grouped.items():
        count, record = source_count(counts, filename, items[0].get("is_data", False))
        require(verify_group_coverage(items) == count, "Incomplete range coverage for " + filename)
        if record:
            verify_count_evidence(filename, record)
            for item in items:
                require(item["schema_version"] == 2 and all(item[field] == record[field] for field in COUNT_FIELDS), "Range/count manifest mismatch")
                validate_config(item, os.path.join(production_dir, item["job"], "run_cfg.py"))
    declared = load_json(os.path.join(production_dir, "production_inputs.json"))
    expected_inputs = set((item["sample"], item["input_file"]) for item in declared)
    require(len(expected_inputs) == len(declared), "Duplicate declared production inputs")
    for unused_sample, filename in expected_inputs:
        unused_count, record = source_count(counts, filename,
            entries[filename].get("is_data", False) if isinstance(entries[filename], dict) else False)
        if record:
            verify_count_evidence(filename, record)
    require(set(grouped) == set(item for item in expected_inputs if source_count(
        counts, item[1], entries[item[1]].get("is_data", False) if isinstance(entries[item[1]], dict) else False)[0] > 0),
        "Missing/extra production inputs")
    return ranges


def validate_plot_reports(rows, report_paths, require_all_crossfeed=True):
    require(report_paths, "Physics plotting requires completed production validation reports; use --allow-incomplete for diagnostics")
    files = {}
    for path in report_paths:
        report = load_json(path)
        require(report.get("status") == "COMPLETE" and report.get("range_coverage_verified") is True,
                "Production report is not fully validated: " + path)
        for record in report.get("files", []):
            canonical = storage_realpath(record["path"])
            require(canonical not in files, "Duplicate file across validation reports")
            files[canonical] = record
    for row in rows:
        require(row["paths"], "Empty plot input group: " + row.get("sample", ""))
        if row["kind"] == "zx_hist":
            continue
        for path in row["paths"]:
            record = files.get(storage_realpath(path))
            require(record is not None, "Plot input absent from validated production: " + path)
            require(record.get("sha256") == file_hash(path), "Plot input changed after validation: " + path)
    selected_paths = [storage_realpath(path) for row in rows for path in row["paths"]]
    require(len(selected_paths) == len(set(selected_paths)), "Duplicate file in plot manifest")
    selected = set(storage_realpath(path) for row in rows if row["kind"] != "zx_hist" for path in row["paths"])
    require(selected == set(files), "Plot manifest omits validated production files or mixes unrelated reports")
    components = set(row.get("component", "").strip() for row in rows if row["process"] == "H cross-feed" and row["kind"] == "mc")
    if require_all_crossfeed:
        require(set(("ZH_HWW", "ZH_HZZ", "ttH")) <= components, "Missing explicitly declared ZH HWW/HZZ/ttH cross-feed components")
    for row in rows:
        if row["kind"] != "zx_hist":
            continue
        for path in row["paths"]:
            metadata = load_json(path + ".validation.json")
            require(metadata.get("status") == "COMPLETE" and metadata.get("sha256") == file_hash(path),
                    "Z+X estimate lacks completed, matching validation: " + path)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Validate a bounded HIG25003 worker output and its immutable job metadata")
    parser.add_argument("--input", required=True)
    parser.add_argument("--verify-config")
    parser.add_argument("--output", required=True)
    arguments = parser.parse_args()
    metadata = load_json(os.path.join(os.path.dirname(arguments.input), "job_provenance.json"))
    if arguments.verify_config:
        validate_config(metadata, arguments.verify_config)
    for library, expected_hash in metadata.get("runtime_libraries", {}).items():
        require(file_hash(library) == expected_hash, "Runtime library changed after job generation: " + library)
    result = validate_chunk(arguments.input, metadata, submitted_config=arguments.verify_config)
    if metadata["schema_version"] == 2:
        require(arguments.verify_config is not None, "Schema 2 worker requires the submitted configuration")
        receipt = load_json("source_preflight.json")
        validate_preflight_receipt(os.path.join(os.path.dirname(arguments.input), "job_provenance.json"), receipt, "run_cfg.py")
        validate_worker_input(metadata, "run_cfg.py")
        result["prefetched_input_checksum_verified"] = True
        result["source_preflight"] = receipt
    result["sha256"] = file_hash(arguments.input)
    result["status"] = "COMPLETE"
    with open(arguments.output, "w") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
