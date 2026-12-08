from __future__ import print_function

import argparse
import collections
import datetime
import imp
import json
import os
import sys
import traceback
import zlib

from ZZAnalysis.AnalysisStep.hig25003_event_ranges import file_hash, require, source_contract


def load(path):
    with open(path) as handle:
        return json.load(handle)


def save(path, value):
    temporary = path + ".partial"
    with open(temporary, "w") as handle:
        json.dump(value, handle, indent=2, sort_keys=True, allow_nan=False)
        handle.write("\n")
    os.rename(temporary, path)


def count(task_path, local, output):
    task = load(task_path)
    require(file_hash(__file__) == task["counter_sha256"], "Source counter changed")
    require(file_hash(task["scanner"]) == task["scanner_sha256"], "Source scanner changed")
    require(file_hash(task["reference_config"]) == task["reference_config_sha256"], "Source reference changed")
    require(file_hash(task["split_policy_proof"]) == task["split_policy_proof_sha256"], "Prior source-policy proof changed")
    contract = source_contract(task["reference_config"])
    require(contract["input_files"] == [task["input_file"]] and contract["has_json"], "Wrong count input/JSON")
    require(contract["source_config_sha256"] == task["source_config_sha256"], "Count source policy changed")
    require(os.path.getsize(local) == task["input_size_bytes"], "Downloaded input size differs from DBS")
    checksum = 1
    with open(local, "rb") as handle:
        for block in iter(lambda: handle.read(1048576), b""):
            checksum = zlib.adler32(block, checksum)
    require("%08x" % (checksum & 0xffffffff) == task["input_adler32"], "Downloaded input checksum differs from DBS")
    require(not os.path.exists(output), "Preserve existing count evidence")
    os.makedirs(output)
    scanner = imp.load_source("hig25003_full_data_source_scanner", task["scanner"])
    source = scanner.original_source(task["reference_config"])
    expected, rejected, unused_prefix = scanner.fwlite_reference(local, task["raw_event_count"], scanner.mask_ranges(source))
    reference, baseline = scanner.source_case(os.path.join(output, "full"), source, local, 0, task["raw_event_count"] + 1)
    require(reference == expected, "PoolSource and independent FWLite+JSON ordered identities differ")
    windows = scanner.slices(len(reference))
    tail_report = None
    if windows:
        tail = windows[-1]
        observed, tail_report = scanner.source_case(os.path.join(output, "tail"), source, local,
                                                   tail["first_event"], tail["event_count"])
        require(observed == reference[tail["first_event"]:], "Eligible tail offset differs from the full source")
    after, eof_report = scanner.source_case(os.path.join(output, "eof"), source, local, len(reference), 5000)
    require(not after, "Eligible end-of-file offset still returns events")
    require(len(reference) + rejected == task["raw_event_count"], "Raw/eligible/rejected counts do not close")
    row = dict(sample=task["sample"], input_file=task["input_file"], raw_event_count=task["raw_event_count"],
               source_eligible_event_count=len(reference), input_adler32=task["input_adler32"],
               input_size_bytes=task["input_size_bytes"], original_analysis_config_sha256=task["reference_config_sha256"],
               source_config_sha256=contract["source_config_sha256"], ordered_input_ids_sha256=scanner.event_digest(reference),
               rejected_by_json=rejected, baseline=baseline, tail=tail_report, eof=eof_report,
               planned_analysis_slices=len(windows), all_analysis_slices_executed=False,
               run_lumi_event_counts=dict(collections.Counter("%d:%d" % identity[:2] for identity in reference)))
    result = dict(status="PASS_SOURCE_SPLITTING_ONLY", count_semantics="post_JSON_eligible_PoolSource_events",
                  validation_method="FULL_ORDERED_POOL_SOURCE_FWLITE_COMPARISON_PLUS_TAIL_AND_EOF_WITH_PRIOR_POLICY_PROOF",
                  checked_at_utc=datetime.datetime.utcnow().isoformat() + "Z", task_sha256=file_hash(task_path),
                  source_config_sha256=contract["source_config_sha256"], files=[row],
                  analysis_events_processed=0, full_2018_coverage=False, physics_approval=False)
    return result


def main():
    parser = argparse.ArgumentParser(description="Count one checksummed Data file with the frozen PoolSource/JSON; no physics analysis")
    parser.add_argument("--task", required=True)
    parser.add_argument("--local-input")
    parser.add_argument("--output", default="count_evidence")
    parser.add_argument("--report", default="source_count.json")
    args = parser.parse_args()
    try:
        local = args.local_input
        if not local:
            with open("input_files/local_files.txt") as handle:
                files = [line.strip() for line in handle if line.strip()]
            require(len(files) == 1, "Expected exactly one prefetched Data input")
            local = files[0]
        result = count(os.path.abspath(args.task), os.path.abspath(local), os.path.abspath(args.output))
        save(args.report, result)
        print("SOURCE_COUNT_PASS raw=%d eligible=%d" % (result["files"][0]["raw_event_count"],
                                                       result["files"][0]["source_eligible_event_count"]))
        return 0
    except Exception as error:
        save(args.report, dict(status="FAILED_SOURCE_COUNT", error=str(error), physics_approval=False))
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
