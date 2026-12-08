#!/usr/bin/env python
from __future__ import print_function

import argparse
import collections
import os
import re
import sys
import json
from ZZAnalysis.AnalysisStep.hig25003_output_validation import validate_chunk, validate_ranges, file_hash
from ZZAnalysis.AnalysisStep.hig25003_pnfs import pnfs_path


CHUNK_PATTERN = re.compile(r"^(.*)_Chunk([0-9]+)$")


def parse_args():
    parser = argparse.ArgumentParser(
        description="Summarize staged HIG-25-003 Condor outputs by sample."
    )
    parser.add_argument("production_dir")
    parser.add_argument(
        "--transfer-dir",
        required=True,
        help="TRANSFER_DIR written in the generated batchScript.sh",
    )
    parser.add_argument("--report", help="also write the summary to this file")
    parser.add_argument("--validation-json")
    parser.add_argument("--allow-legacy", action="store_true", help="Diagnostic schema-only inspection; never approves production")
    return parser.parse_args()


def chunk_directories(production_dir):
    chunks = []
    for name in os.listdir(production_dir):
        path = os.path.join(production_dir, name)
        match = CHUNK_PATTERN.match(name)
        if match and os.path.isdir(path):
            chunks.append((match.group(1), int(match.group(2)), name))
    return sorted(chunks, key=lambda item: (item[0], item[1]))


def read_status(path):
    path = pnfs_path(path)
    if not os.path.isfile(path):
        return None
    with open(path) as handle:
        return handle.read().strip()


def classify(output_directory, expected=None):
    output_directory = pnfs_path(output_directory)
    status = read_status(os.path.join(output_directory, "exitStatus.txt"))
    root_path = os.path.join(output_directory, "ZZ4lAnalysis.root")
    if status is None:
        return "missing"
    if status != "0":
        return "failed"
    if not os.path.isfile(root_path) or os.path.getsize(root_path) == 0:
        return "incomplete"
    try:
        validate_chunk(root_path, expected, require_provenance=expected is not None,
                       verify_worker=expected is not None, verify_hash=expected is not None)
    except Exception:
        return "incomplete"
    return "complete"


def make_report(args):
    production_dir = os.path.abspath(args.production_dir)
    production_name = os.path.basename(production_dir.rstrip(os.sep))
    staged_base = os.path.join(pnfs_path(os.path.abspath(args.transfer_dir)), production_name)
    chunks = chunk_directories(production_dir)
    if not chunks:
        raise RuntimeError("No *_ChunkN directories found in %s" % production_dir)
    legacy = getattr(args, "allow_legacy", False)
    ranges = None if legacy else validate_ranges(production_dir)
    expected = dict((item["job"], item) for item in ranges) if ranges else {}
    if ranges and set(expected) != set(chunk for unused_sample, unused_index, chunk in chunks):
        raise RuntimeError("Local chunks do not match the event-range manifest")
    validated = []

    per_sample = collections.defaultdict(collections.Counter)
    totals = collections.Counter()
    for sample, unused_index, chunk in chunks:
        directory = os.path.join(staged_base, chunk)
        state = classify(directory, expected.get(chunk))
        if state == "complete" and getattr(args, "validation_json", None):
            path = os.path.join(directory, "ZZ4lAnalysis.root")
            record = validate_chunk(path, expected.get(chunk), require_provenance=not legacy, verify_worker=not legacy, verify_hash=not legacy)
            record["sha256"] = file_hash(path)
            validated.append(record)
        per_sample[sample]["expected"] += 1
        per_sample[sample][state] += 1
        totals["expected"] += 1
        totals[state] += 1

    lines = []
    lines.append("production=%s" % production_dir)
    lines.append("staged_base=%s" % staged_base)
    lines.append(
        "%-55s %8s %8s %8s %10s %8s"
        % ("sample", "expected", "complete", "failed", "incomplete", "missing")
    )
    for sample in sorted(per_sample):
        counts = per_sample[sample]
        lines.append(
            "%-55s %8d %8d %8d %10d %8d"
            % (
                sample,
                counts["expected"],
                counts["complete"],
                counts["failed"],
                counts["incomplete"],
                counts["missing"],
            )
        )
    lines.append(
        "%-55s %8d %8d %8d %10d %8d"
        % (
            "TOTAL",
            totals["expected"],
            totals["complete"],
            totals["failed"],
            totals["incomplete"],
            totals["missing"],
        )
    )
    if getattr(args, "validation_json", None):
        with open(args.validation_json, "w") as handle:
            json.dump(dict(status="COMPLETE" if not legacy and totals["complete"] == totals["expected"] else "INCOMPLETE",
                           range_coverage_verified=not legacy, files=validated, production=production_dir),
                      handle, indent=2, sort_keys=True)
    return "\n".join(lines) + "\n", totals


def main():
    args = parse_args()
    try:
        report, totals = make_report(args)
    except Exception as error:
        print("ERROR: %s" % error, file=sys.stderr)
        return 2
    sys.stdout.write(report)
    if args.report:
        with open(args.report, "w") as handle:
            handle.write(report)
    return 0 if totals["complete"] == totals["expected"] else 1


if __name__ == "__main__":
    sys.exit(main())
