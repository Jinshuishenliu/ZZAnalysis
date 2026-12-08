#!/usr/bin/env python
from __future__ import print_function

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys


REPOSITORY = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def command(directory, arguments):
    process = subprocess.Popen(["git", "-C", directory] + arguments,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    output = process.communicate()[0].decode("utf-8", "replace")
    return process.returncode, output.strip()


def file_hash(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def apply_dependencies(source, check=False):
    with open(os.path.join(REPOSITORY, "AnalysisStep/data/hig25003/dependencies.json")) as handle:
        lock = json.load(handle)
    pending = []
    for entry in lock["dependencies"]:
        directory = os.path.join(source, entry["name"])
        status, commit = command(directory, ["rev-parse", "HEAD"])
        if status or commit != entry["commit"]:
            raise RuntimeError("Wrong dependency commit for " + entry["name"] + ": " + commit)
        patch = os.path.join(REPOSITORY, entry["patch"])
        if file_hash(patch) != entry["sha256"]:
            raise RuntimeError("Dependency patch checksum mismatch: " + patch)
        applied, unused_output = command(directory, ["apply", "--reverse", "--check", patch])
        if applied == 0:
            print(entry["name"] + ": already applied")
            continue
        status, output = command(directory, ["apply", "--check", patch])
        if status:
            raise RuntimeError("Conflicting dependency modifications in " + directory + "\n" + output)
        pending.append((directory, patch))
        print(entry["name"] + ": patch applicable")
    build_source = os.path.join(REPOSITORY, lock["mela_build_file"])
    build_target = os.path.join(source, "JHUGenMELA/MELA/BuildFile.xml")
    if os.path.exists(build_target) and file_hash(build_target) != file_hash(build_source):
        raise RuntimeError("Refusing to overwrite a different MELA BuildFile: " + build_target)
    if check:
        return
    for directory, patch in pending:
        status, output = command(directory, ["apply", patch])
        if status:
            raise RuntimeError("Cannot apply " + patch + "\n" + output)
    if not os.path.exists(build_target):
        shutil.copyfile(build_source, build_target)


def main():
    parser = argparse.ArgumentParser(description="Apply pinned HIG-25-003 source patches without resetting dependency worktrees")
    parser.add_argument("--cmssw-src", default=os.path.join(os.environ.get("CMSSW_BASE", ""), "src"))
    parser.add_argument("--check", action="store_true", help="Check base commits, checksums and patch applicability; do not write")
    args = parser.parse_args()
    try:
        apply_dependencies(os.path.abspath(args.cmssw_src), args.check)
    except (RuntimeError, IOError, ValueError) as error:
        print("ERROR: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
