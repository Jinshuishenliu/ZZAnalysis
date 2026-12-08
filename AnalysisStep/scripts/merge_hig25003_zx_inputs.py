#!/usr/bin/env python
from __future__ import print_function

import argparse
import csv
import glob
import os
import shutil
import subprocess
import sys
import json
from ZZAnalysis.AnalysisStep.hig25003_output_validation import validate_chunk, validate_root, file_hash, load_json, require
from ZZAnalysis.AnalysisStep.hig25003_event_ranges import verify_group_coverage
from ZZAnalysis.AnalysisStep.hig25003_pnfs import pnfs_path


def parse_args():
    parser = argparse.ArgumentParser(
        description="Merge complete staged chunk outputs for the HIG-25-003 Z+X runners."
    )
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def read_manifest(path):
    rows = []
    base_directory = os.path.dirname(os.path.abspath(path))
    with open(path) as handle:
        reader = csv.DictReader(handle)
        required = set(("alias", "path", "expected"))
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise RuntimeError("Manifest is missing columns: %s" % ", ".join(sorted(missing)))
        for row in reader:
            pattern = row["path"].strip()
            if not os.path.isabs(pattern):
                pattern = os.path.join(base_directory, pattern)
            rows.append((row["alias"].strip(), pnfs_path(pattern), int(row["expected"])))
    if not rows:
        raise RuntimeError("Manifest contains no rows")
    return rows


def verify_inputs(alias, paths, expected):
    require(len(set(os.path.realpath(path) for path in paths)) == len(paths), "Duplicate merge inputs")
    if len(paths) != expected:
        raise RuntimeError(
            "%s has %d ROOT files, expected %d" % (alias, len(paths), expected)
        )
    for path in paths:
        status_path = os.path.join(os.path.dirname(path), "exitStatus.txt")
        if not os.path.isfile(status_path):
            raise RuntimeError("Missing %s" % status_path)
        with open(status_path) as handle:
            status = handle.read().strip()
        if status != "0":
            raise RuntimeError("%s contains status %s" % (status_path, status))
        if os.path.getsize(path) == 0:
            raise RuntimeError("Empty ROOT file %s" % path)
        validate_chunk(path, required_trees=("ZZTree", "CRZLTree", "CRZLLTree"), verify_worker=True, verify_hash=True)
    ranges = {}
    for path in paths:
        metadata = load_json(os.path.join(os.path.dirname(path), "job_provenance.json"))
        ranges.setdefault((metadata["sample"], metadata["input_file"]), []).append(metadata)
    for items in ranges.values():
        verify_group_coverage(items)


def run_hadd(target, sources, dry_run):
    if len(sources) == 1:
        print("copy %s -> %s" % (sources[0], target))
        if not dry_run:
            shutil.copy2(sources[0], target)
        return
    command = ["hadd", "-f", target] + list(sources)
    print(" ".join(command[:3]) + " ... (%d inputs)" % len(sources))
    if not dry_run:
        subprocess.check_call(command)


def merge_alias(alias, paths, output_dir, batch_size, dry_run):
    alias_dir = os.path.join(output_dir, alias)
    target = os.path.join(alias_dir, "ZZ4lAnalysis.root")
    partial_dir = os.path.join(output_dir, ".merge_%s" % alias)
    if dry_run:
        print("%s -> %s" % (alias, target))
    else:
        if not os.path.isdir(alias_dir):
            os.makedirs(alias_dir)
        if os.path.isdir(partial_dir):
            shutil.rmtree(partial_dir)
        os.makedirs(partial_dir)

    partials = []
    for index, start in enumerate(range(0, len(paths), batch_size)):
        batch = paths[start : start + batch_size]
        partial = os.path.join(partial_dir, "part_%04d.root" % index)
        run_hadd(partial, batch, dry_run)
        partials.append(partial)
    if len(partials) == 1:
        print("move %s -> %s" % (partials[0], target))
        if not dry_run:
            if os.path.exists(target):
                os.remove(target)
            shutil.move(partials[0], target)
    else:
        run_hadd(target, partials, dry_run)
    if not dry_run:
        validate_root(target, required_trees=("ZZTree", "CRZLTree", "CRZLLTree"))
        with open(os.path.join(alias_dir, "merge_provenance.json"), "w") as handle:
            json.dump(dict(sources=[dict(path=os.path.realpath(path), sha256=file_hash(path)) for path in paths],
                           output_sha256=file_hash(target)), handle, indent=2, sort_keys=True)
        shutil.rmtree(partial_dir)


def main():
    args = parse_args()
    if args.batch_size < 2:
        print("ERROR: --batch-size must be at least 2", file=sys.stderr)
        return 2
    try:
        rows = read_manifest(args.manifest)
        output_dir = pnfs_path(os.path.abspath(args.output_dir))
        if not args.dry_run and not os.path.isdir(output_dir):
            os.makedirs(output_dir)
        for alias, pattern, expected in rows:
            paths = sorted(glob.glob(pattern))
            verify_inputs(alias, paths, expected)
            merge_alias(
                alias,
                paths,
                output_dir,
                args.batch_size,
                args.dry_run,
            )
    except Exception as error:
        print("ERROR: %s" % error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
