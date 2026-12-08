from __future__ import print_function

import ast
import collections
import gzip
import hashlib
import json
import numbers
import os
import re
import subprocess
import time


from ZZAnalysis.AnalysisStep.hig25003_output_validation import file_hash, require


def save(path, value):
    with open(path, "w") as handle:
        json.dump(value, handle, indent=2, sort_keys=True, allow_nan=False)
        handle.write("\n")


def event_digest(identities):
    text = "\n".join("%d:%d:%d" % identity for identity in identities)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def parse_id_log(text):
    identities = [tuple(int(value) for value in match) for match in
                  re.findall(r">>> processing event #\s*run:\s*(\d+)\s+lumi:\s*(\d+)\s+event:\s*(\d+)", text)]
    totals = re.findall(r">>> processed (\d+) events", text)
    require(len(totals) == 1 and int(totals[0]) == len(identities), "Missing/truncated/ambiguous AsciiOutput event identities")
    require(len(set(identities)) == len(identities), "Duplicate identities within a source-only case")
    return identities


def slices(count, maximum=5000):
    require(isinstance(count, numbers.Integral) and not isinstance(count, bool) and count >= 0, "Invalid certified event count")
    require(isinstance(maximum, numbers.Integral) and not isinstance(maximum, bool) and maximum > 0, "Invalid chunk limit")
    return [dict(first_event=start, event_count=min(maximum, count - start)) for start in range(0, count, maximum)]


def verify_partition(reference, pieces):
    require(len(set(reference)) == len(reference), "Reference contains duplicate identities")
    require(all(len(piece) <= 5000 for piece in pieces), "Source split exceeds 5000 events")
    flattened = [identity for piece in pieces for identity in piece]
    require(flattened == reference, "Split identities differ from the full unsplit source sequence")
    require(len(set(flattened)) == len(flattened), "Splits overlap")
    return dict(ordered_identity_match=True, missing=0, extra=0, overlap=0, events=len(reference))


def original_source(path):
    import FWCore.ParameterSet.Config as cms
    with open(path) as handle:
        module = ast.parse(handle.read())
    assignments = [node for node in module.body if isinstance(node, ast.Assign) and any(
        isinstance(target, ast.Attribute) and target.attr == "source" and isinstance(target.value, ast.Name)
        and target.value.id == "process" for target in node.targets)]
    require(len(assignments) == 1, "Cannot isolate the original PoolSource")
    isolated = ast.parse("")
    isolated.body = assignments
    process = cms.Process("SOURCEONLY")
    eval(compile(isolated, path, "exec"), dict(process=process, cms=cms))
    require(process.source.type_() == "PoolSource", "Unexpected source type")
    require(len(process.source.lumisToProcess) > 0, "Data source has no JSON mask")
    return process.source


def mask_ranges(source):
    result = collections.defaultdict(list)
    for value in source.lumisToProcess:
        first, last = str(value).split("-")
        run_first, lumi_first = [int(part) for part in first.split(":")]
        run_last, lumi_last = [int(part) for part in last.split(":")]
        require(run_first == run_last, "Cross-run JSON interval not supported")
        result[run_first].append((lumi_first, lumi_last))
    return result


def in_mask(identity, ranges):
    return any(first <= identity[1] <= last for first, last in ranges.get(identity[0], []))


def fwlite_reference(local, raw_count, ranges):
    import ROOT
    from DataFormats.FWLite import Events
    ROOT.gROOT.SetBatch(True)
    events = Events(str(local))
    require(int(events.size()) == raw_count, "FWLite raw file count differs from DBS")
    accepted = []
    rejected = 0
    prefix_scan = None
    for index, event in enumerate(events):
        auxiliary = event.eventAuxiliary()
        identity = (int(auxiliary.run()), int(auxiliary.luminosityBlock()), int(auxiliary.event()))
        if in_mask(identity, ranges):
            accepted.append(identity)
            if len(accepted) == 5000:
                prefix_scan = index + 1
        else:
            rejected += 1
    require(len(accepted) + rejected == raw_count, "FWLite scan incomplete")
    require(len(set(accepted)) == len(accepted), "Duplicate certified identities in input file")
    return accepted, rejected, prefix_scan


def source_case(directory, source, local, offset, count):
    import FWCore.ParameterSet.Config as cms
    if not os.path.isdir(directory):
        os.makedirs(directory)
    process = cms.Process("SOURCEONLY")
    process.source = source.clone(fileNames=cms.untracked.vstring("file:" + str(local)), skipEvents=cms.untracked.uint32(offset))
    process.maxEvents = cms.untracked.PSet(input=cms.untracked.int32(count))
    process.options = cms.untracked.PSet(numberOfThreads=cms.untracked.uint32(1), numberOfStreams=cms.untracked.uint32(1),
                                        wantSummary=cms.untracked.bool(True))
    process.load("FWCore.MessageService.MessageLogger_cfi")
    process.MessageLogger.cerr.FwkReport.reportEvery = 5000
    process.identities = cms.OutputModule("AsciiOutputModule", verbosity=cms.untracked.uint32(1),
                                         prescale=cms.untracked.uint32(1), outputCommands=cms.untracked.vstring("drop *"))
    process.output = cms.EndPath(process.identities)
    config = os.path.join(directory, "run_cfg.py")
    with open(config, "w") as handle:
        handle.write(process.dumpPython())
    log_path = os.path.join(directory, "log.txt")
    started = time.time()
    with open(log_path, "w") as handle:
        status = subprocess.call(["timeout", "--kill-after=10", "120", "cmsRun", config], cwd=directory,
                                 stdout=handle, stderr=subprocess.STDOUT)
    with open(log_path) as handle:
        text = handle.read()
    require(status == 0, "Source-only cmsRun failed with status %d: %s" % (status, log_path))
    identities = parse_id_log(text)
    with gzip.open(os.path.join(directory, "event_ids.txt.gz"), "wb") as handle:
        for identity in identities:
            handle.write(("%d:%d:%d\n" % identity).encode("ascii"))
    record = dict(offset=offset, maximum=count, observed_events=len(identities), exit_code=status,
                  seconds=time.time() - started, event_ids_sha256=event_digest(identities), config_sha256=file_hash(config),
                  log_sha256=file_hash(log_path), first=list(identities[0]) if identities else None,
                  last=list(identities[-1]) if identities else None)
    save(os.path.join(directory, "case_report.json"), record)
    return identities, record
