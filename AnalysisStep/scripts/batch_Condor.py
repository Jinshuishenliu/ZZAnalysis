#!/bin/env python
from __future__ import print_function

import sys
import imp
import copy
import os
import shutil
import pickle
import math
import pprint
import subprocess
import json
import numbers
import hashlib
from datetime import date
from optparse import OptionParser
from ZZAnalysis.AnalysisStep.eostools import *
from ZZAnalysis.AnalysisStep.readSampleInfo import *
from ZZAnalysis.AnalysisStep.hig25003_crossfeed import validate_sample_normalization, hww_production_metadata
from ZZAnalysis.AnalysisStep import hig25003_systematics
from ZZAnalysis.AnalysisStep import hig25003_pnfs as STORAGE
from ZZAnalysis.AnalysisStep import hig25003_event_ranges as EVENT_RANGES

if(sys.version_info.major < 3):
    input = raw_input

def validate_hig25003_sample(sample, settings):
    return validate_sample_normalization(sample, settings)

def configure_sample_systematics(settings, enabled=False):
    return hig25003_systematics.configure(settings["::variables"], settings["::pyFragments"], enabled)

def chunks(l, n):
    return [l[i:i+n] for i in range(0, len(l), n)]

def split(comps, eventsPerJob=0, eventCounts=None):
    splitComps = []
    for comp in comps:
        if eventsPerJob:
            if len(set(comp.files)) != len(comp.files):
                raise ValueError("Duplicate input files in sample " + comp.name)
            jobIndex = 0
            for inputFile in comp.files:
                is_data = bool(getattr(comp, "variables", {}).get("PD", ""))
                eventCount, countRecord = EVENT_RANGES.source_count(eventCounts, inputFile, is_data)
                if countRecord:
                    EVENT_RANGES.verify_count_evidence(inputFile, countRecord)
                for firstEvent in range(0, eventCount, eventsPerJob):
                    newComp = copy.deepcopy(comp)
                    newComp.files = [inputFile]
                    newComp.skipEvents = firstEvent
                    newComp.maxEvents = min(eventsPerJob, eventCount - firstEvent)
                    newComp.inputEventCount = countRecord["raw_event_count"] if countRecord else eventCount
                    newComp.sourceCountRecord = copy.deepcopy(countRecord)
                    newComp.name = '{name}_Chunk{index}'.format(name=comp.name, index=jobIndex)
                    splitComps.append(newComp)
                    jobIndex += 1
            print(comp.name, ": bounded event-range jobs=", jobIndex)
            continue
        chunkSize = 1
        numJobs = 0
### Interpret splitFactor = # of jobs:
#        if hasattr( comp, 'splitFactor') and comp.splitFactor>1:
#            chunkSize = len(comp.files) / comp.splitFactor
#             if len(comp.files) % comp.splitFactor:
#                 chunkSize += 1
### Interpret splitFactor = #files/job
        if hasattr( comp, 'splitFactor') : #and comp.splitFactor<len(comp.files)
            chunkSize = comp.splitFactor
            for ichunk, chunk in enumerate( chunks( comp.files, chunkSize)):
                numJobs=numJobs+1
                newComp = copy.deepcopy(comp)
                newComp.files = chunk
                newComp.name = '{name}_Chunk{index}'.format(name=newComp.name,
                                                       index=ichunk)
                splitComps.append( newComp )
        else:
            numJobs=1
            splitComps.append( comp )
        print(comp.name, ": files=", len(comp.files), ' chunkSize=', chunkSize, "jobs=", numJobs)
    return splitComps


def _batchScriptBase(remoteDir='', runCommand='', statusLabel='cmsRun', prefetchInputs=False, prefetchCacheDir='', useEl7Container=True, maxRunAttempts=1, maxPrefetchAttempts=3):
   '''prepare the Condor version of the batch script, to run on HTCondor'''
   script = """#!/bin/bash
SUBMIT_DIR=$1
TRANSFER_DIR=__REMOTE_DIR__
ZZ_PREFETCH_INPUTS=__PREFETCH_INPUTS__
ZZ_PREFETCH_CACHE_DIR=__PREFETCH_CACHE_DIR__
ZZ_USE_EL7_CONTAINER=__USE_EL7_CONTAINER__
ZZ_RUN_MAX_ATTEMPTS=__RUN_MAX_ATTEMPTS__
ZZ_PREFETCH_MAX_ATTEMPTS=__PREFETCH_MAX_ATTEMPTS__
ZZ_BOOTSTRAP_COMPLETE=0

publish_exit_status() {
    status_output_dir=$1
    status_value=$2
    status_local_path="${_CONDOR_SCRATCH_DIR:-$PWD}/exitStatus.txt"
    if ! printf '%s' "$status_value" > "$status_local_path"; then
        echo "ERROR: cannot write final local exit status" >&2
        return 106
    fi
    if ! cp -f "$status_local_path" "$status_output_dir/exitStatus.txt.partial"; then
        echo "ERROR: cannot transfer final exit status to $status_output_dir" >&2
        return 106
    fi
    if ! mv -f "$status_output_dir/exitStatus.txt.partial" "$status_output_dir/exitStatus.txt"; then
        echo "ERROR: cannot publish final exit status in $status_output_dir" >&2
        return 106
    fi
}

record_bootstrap_failure() {
    failure_status=$?
    if [ "$failure_status" -ne 0 ] && [ "$ZZ_BOOTSTRAP_COMPLETE" = "0" ]; then
        set +e
        echo "Bootstrap failed with status ${failure_status} at $(date -u +%FT%TZ)" | tee -a prefetch.log
        if [ -n "$TRANSFER_DIR" ]; then
            failure_directory="$TRANSFER_DIR/$(basename "$(dirname "$SUBMIT_DIR")")/$(basename "$SUBMIT_DIR")"
            if mkdir -p "$failure_directory" && rm -f "$failure_directory/exitStatus.txt" "$failure_directory/exitStatus.txt.partial"; then
                cp prefetch.log "$failure_directory/prefetch.log" || echo "ERROR: cannot transfer bootstrap diagnostics" >&2
                publish_exit_status "$failure_directory" "$failure_status" || echo "ERROR: cannot publish bootstrap failure status" >&2
            else
                echo "ERROR: cannot prepare bootstrap failure directory: $failure_directory" >&2
            fi
        fi
    fi
}
trap record_bootstrap_failure EXIT

uname -srm

# CMS env needs to be set manually in al9
export VO_CMS_SW_DIR=/cvmfs/cms.cern.ch
source $VO_CMS_SW_DIR/cmsset_default.sh 

setup_cmssw_runtime() {
    if ! runtime_project=$(cd "$SUBMIT_DIR" && pwd -P); then
        echo "ERROR: cannot resolve CMSSW submit directory: $SUBMIT_DIR" | tee -a prefetch.log
        return 110
    fi
    while [ "$runtime_project" != "/" ] && [ ! -f "$runtime_project/.SCRAM/Environment" ]; do
        runtime_project=$(dirname "$runtime_project")
    done
    runtime_arch=${SCRAM_ARCH:-}
    if [ -z "$runtime_arch" ] || [ ! -f "$runtime_project/config/scram_version" ] || [ ! -f "$runtime_project/.SCRAM/$runtime_arch/Environment" ]; then
        echo "ERROR: missing CMSSW project/version/architecture metadata: $runtime_project ($runtime_arch)" | tee -a prefetch.log
        return 110
    fi
    runtime_scram_version=$(cat "$runtime_project/config/scram_version") || return 110
    if [ -z "$runtime_scram_version" ]; then
        echo "ERROR: empty project SCRAM version: $runtime_project" | tee -a prefetch.log
        return 110
    fi
    export SCRAM_VERSION="$runtime_scram_version"
    echo "CMSSW bootstrap: project=$runtime_project SCRAM=$SCRAM_VERSION arch=$runtime_arch" | tee -a prefetch.log
    runtime_stderr="${_CONDOR_SCRATCH_DIR:-$PWD}/scram_runtime_stderr.txt"
    runtime_status=0
    runtime_environment=$(cd "$runtime_project" && scram runtime -sh 2> "$runtime_stderr") || runtime_status=$?
    if [ -s "$runtime_stderr" ]; then
        cat "$runtime_stderr" | tee -a prefetch.log >&2
    fi
    if [ "$runtime_status" -ne 0 ]; then
        echo "ERROR: SCRAM runtime initialization failed with status $runtime_status" | tee -a prefetch.log
        return 110
    fi
    if [ -z "$runtime_environment" ] || ! eval "$runtime_environment"; then
        echo "ERROR: SCRAM did not provide a valid runtime environment" | tee -a prefetch.log
        return 110
    fi
    if [ -z "${CMSSW_BASE:-}" ] || [ ! "$CMSSW_BASE" -ef "$runtime_project" ] || [ "${SCRAM_ARCH:-}" != "$runtime_arch" ] || ! command -v cmsRun >/dev/null; then
        echo "ERROR: initialized CMSSW runtime does not match the submitted project/architecture or lacks cmsRun" | tee -a prefetch.log
        return 110
    fi
}

setup_proxy() {
    if ! command -v voms-proxy-info >/dev/null; then
        echo "ERROR: voms-proxy-info is required to validate the CMS proxy" | tee -a prefetch.log
        return 108
    fi
    proxy_candidates=("${X509_USER_PROXY:-}")
    if [ -n "${_CONDOR_SCRATCH_DIR:-}" ]; then
        while IFS= read -r candidate; do
            proxy_candidates+=("$candidate")
        done < <(find "$_CONDOR_SCRATCH_DIR" -maxdepth 1 -type f -name 'x509up*' -print)
    fi
    proxy_candidates+=("$HOME/x509up_u$(id -u)" "/user/$USER/x509up_u$(id -u)" "/tmp/x509up_u$(id -u)")
    proxy_selected=0
    for candidate in "${proxy_candidates[@]}"; do
        [ -n "$candidate" ] && [ -r "$candidate" ] || continue
        proxy_seconds=$(voms-proxy-info -file "$candidate" -timeleft 2>/dev/null) || continue
        cms_seconds=$(voms-proxy-info -file "$candidate" -actimeleft 2>/dev/null) || continue
        case "$proxy_seconds:$cms_seconds" in *[!0-9:]*|:|:*|*:) continue ;; esac
        if [ "$proxy_seconds" -lt "${ZZ_PROXY_MIN_SECONDS:-3600}" ] || [ "$cms_seconds" -lt "${ZZ_PROXY_MIN_SECONDS:-3600}" ]; then
            echo "Ignoring expired/short-lived proxy: $candidate (proxy=${proxy_seconds}s, VOMS=${cms_seconds}s)" | tee -a prefetch.log
            continue
        fi
        if ! voms-proxy-info -file "$candidate" -fqan 2>/dev/null | grep -qE '^/cms(/|$)'; then
            continue
        fi
        export X509_USER_PROXY="$candidate"
        proxy_selected=1
        echo "Using CMS proxy: $candidate (proxy=${proxy_seconds}s, VOMS=${cms_seconds}s)" | tee -a prefetch.log
        break
    done
    if [ "$proxy_selected" -ne 1 ]; then
        echo "ERROR: no CMS proxy with at least ${ZZ_PROXY_MIN_SECONDS:-3600}s remaining; refresh on the submit node or copy a fresh proxy to the shared home" | tee -a prefetch.log
        return 108
    fi
    if [ -d /etc/grid-security/certificates ]; then
        export X509_CERT_DIR=/etc/grid-security/certificates
    fi
}

prefetch_inputs() {
    setup_proxy || exit 108
    first_prefetch_attempt="${ZZ_PREFETCH_ATTEMPT:-1}"
    last_prefetch_attempt=$((first_prefetch_attempt + ZZ_PREFETCH_MAX_ATTEMPTS - 1))
    python_cmd=$(command -v python3 || command -v python || true)
    if [ -z "$python_cmd" ]; then
        echo "ERROR: python not found for input prefetch"
        exit 102
    fi
    export XrdSecPROTOCOL=${XrdSecPROTOCOL:-gsi}
    export XRD_NETWORKSTACK=${XRD_NETWORKSTACK:-IPv4}
    export XRD_CONNECTIONWINDOW=${XRD_CONNECTIONWINDOW:-15}
    export XRD_CONNECTIONRETRY=${XRD_CONNECTIONRETRY:-1}
    export XRD_REQUESTTIMEOUT=${XRD_REQUESTTIMEOUT:-60}
    export XRD_CPINITTIMEOUT=${XRD_CPINITTIMEOUT:-60}
    prefetch_deadline=$((SECONDS + ${ZZ_PREFETCH_TOTAL_TIMEOUT:-1800}))
    echo "XRootD: $(xrdcp --version 2>&1); network=$XRD_NETWORKSTACK; total prefetch budget=${ZZ_PREFETCH_TOTAL_TIMEOUT:-1800}s" | tee -a prefetch.log

    prefetch_attempt=$first_prefetch_attempt
    while [ "$prefetch_attempt" -le "$last_prefetch_attempt" ]; do
    echo "Prefetching input files to local scratch, attempt ${prefetch_attempt}"
    rm -rf input_files
    mkdir -p input_files
    prefetch_failed=0

    "$python_cmd" - <<'PY' > input_files/source_files.txt || exit 102
import re

with open("run_cfg.py") as handle:
    text = handle.read()
match = re.search(r"^\s*fileNames\s*=\s*cms\.untracked\.vstring\((.*?)\),\s*$", text, re.M | re.S)
if not match:
    match = re.search(r"process\.source\.fileNames\s*=\s*cms\.untracked\.vstring\((.*?)\)", text, re.M | re.S)
if not match:
    raise RuntimeError("Could not find fileNames in run_cfg.py")
for single, double in re.findall(r"'([^']+)'|\\\"([^\\\"]+)\\\"", match.group(1)):
    value = single or double
    if value:
        print(value)
PY
    if [ "$?" -ne 0 ] || [ ! -s input_files/source_files.txt ]; then
        echo "ERROR: input file parsing failed" | tee -a prefetch.log
        exit 102
    fi

    : > input_files/local_files.txt
    while IFS= read -r src; do
        [ -z "$src" ] && continue
        rel="${src#root://cms-xrd-global.cern.ch/}"
        rel="${rel#root://xrootd-cms.infn.it/}"
        rel="${rel#root://cmsxrootd.fnal.gov/}"
        rel="${rel#root://eoscms.cern.ch//eos/cms}"
        rel="${rel#root://eoscms.cern.ch/}"
        rel="/${rel#/}"
        dest="input_files/$(basename "$rel")"
        copied=0

        if [ -n "${ZZ_PREFETCH_CACHE_DIR:-}" ]; then
            cache_file="${ZZ_PREFETCH_CACHE_DIR%/}/$(basename "$rel")"
            if [ -f "${cache_file}.complete" ] && [ -s "$cache_file" ]; then
                echo "cp $cache_file -> $dest"
                if cp "$cache_file" "${dest}.tmp"; then
                    mv "${dest}.tmp" "$dest"
                    copied=1
                fi
                rm -f "${dest}.tmp"
            fi
        fi

        if [ "$copied" -ne 1 ]; then
            redirectors="${ZZ_XRD_REDIRECTORS:-root://xrootd-cms.infn.it/ root://cms-xrd-global.cern.ch/ root://cmsxrootd.fnal.gov/}"
            redirector_list=($redirectors)
            nredirectors=${#redirector_list[@]}
            if [ "$nredirectors" -eq 0 ]; then
                echo "ERROR: no XRootD redirectors configured"
                exit 103
            fi
            rotate=$(( (prefetch_attempt - 1) % nredirectors ))
            for ((i=0; i<nredirectors; i++)); do
                redirector="${redirector_list[$(((i + rotate) % nredirectors))]}"
                url="${redirector}${rel}"
                remaining=$((prefetch_deadline - SECONDS))
                if [ "$remaining" -le 0 ]; then
                    echo "ERROR: total prefetch time budget exhausted" | tee -a prefetch.log
                    exit 101
                fi
                attempt_timeout=${ZZ_XRD_ATTEMPT_TIMEOUT:-300}
                if [ "$remaining" -lt "$attempt_timeout" ]; then attempt_timeout=$remaining; fi
                echo "$(date -u +%FT%TZ) xrdcp $url -> $dest (timeout=${attempt_timeout}s)" | tee -a prefetch.log
                copy_status=0
                timeout --signal=TERM --kill-after=10 "$attempt_timeout" env XRD_CPTIMEOUT="$attempt_timeout" xrdcp --silent --force --retry 0 --streams 1 --cksum adler32:print "$url" "${dest}.tmp" >> prefetch.log 2>&1 || copy_status=$?
                if [ "$copy_status" -eq 0 ] && [ -s "${dest}.tmp" ]; then
                    mv "${dest}.tmp" "$dest"
                    copied=1
                    break
                fi
                echo "xrdcp failed: status=$copy_status, source=$url" | tee -a prefetch.log
                rm -f "${dest}.tmp"
            done
        fi

        if [ "$copied" -ne 1 ]; then
            echo "ERROR: failed to prefetch $src"
            prefetch_failed=1
            break
        fi
        printf '%s\\n' "$PWD/$dest" >> input_files/local_files.txt
    done < input_files/source_files.txt

    if [ "$prefetch_failed" -ne 0 ]; then
        prefetch_attempt=$((prefetch_attempt + 1))
        if [ "$prefetch_attempt" -le "$last_prefetch_attempt" ]; then
            remaining=$((prefetch_deadline - SECONDS))
            retry_delay=${ZZ_PREFETCH_RETRY_DELAY:-60}
            if [ "$remaining" -lt "$retry_delay" ]; then retry_delay=$remaining; fi
            if [ "$retry_delay" -gt 0 ]; then sleep "$retry_delay"; fi
        fi
        continue
    fi

    "$python_cmd" - <<'PY'
local_files = [line.strip() for line in open("input_files/local_files.txt") if line.strip()]
if not local_files:
    raise RuntimeError("No local input files were prefetched")
with open("run_cfg.py", "a") as handle:
    handle.write("\\n# Local input override added by batchScript.sh after xrdcp prefetch.\\n")
    handle.write("process.source.fileNames = cms.untracked.vstring(\\n")
    for local_file in local_files:
        handle.write("    %r,\\n" % ("file:" + local_file,))
    handle.write(")\\n")
PY
    touch input_files/prefetch.done
    return 0
    done

    echo "ERROR: failed to prefetch inputs after ${ZZ_PREFETCH_MAX_ATTEMPTS} attempt(s)"
    exit 101
}

is_retryable_run_failure() {
    [ -f log.txt ] || return 1
    grep -aEq 'FileReadError|Fatal Root Error|TBasket::ReadBasketBuffers|TStreamerInfo::ReadBuffer|TBranch::GetEntry|TTree::GetEntry|RootPrimaryFileSequence|RootInputFileSequence|InputSource::closeFile|RootFile::~RootFile|Operation expired|Xrd|A fatal system signal has occurred: segmentation violation|Fatal system signal has occurred during exit|MagVolume::~MagVolume|VolumeBasedMagneticField::~VolumeBasedMagneticField|Module: none \\(crashed\\)' log.txt
}

prepare_retry_attempt() {
    attempt=$1
    if [ -f log.txt ]; then
        mv log.txt "log_attempt${attempt}.txt"
        gzip -f "log_attempt${attempt}.txt"
    fi
    rm -f ZZ4lAnalysis.root ZZ4lAnalysis.root.recovered ZZ4lAnalysis.root.corrupted ZZ4lAnalysis.root.empty
    if [ "$ZZ_PREFETCH_INPUTS" = "1" ]; then
        rm -f input_files/prefetch.done input_files/local_files.txt input_files/*.root
        export ZZ_PREFETCH_ATTEMPT=$((attempt + 1))
        prefetch_inputs
    fi
}

EL7_IMAGE=/cvmfs/unpacked.cern.ch/gitlab-registry.cern.ch/cms-cat/cmssw-lxplus/cmssw-el7-lxplus:latest/
if [ "$ZZ_USE_EL7_CONTAINER" = "1" ] && [ -z "${ZZ_INSIDE_EL7:-}" ]; then
    release=$(cat /etc/redhat-release 2>/dev/null || true)
    if ! echo "$release" | grep -q "release 7"; then
        if [ "$ZZ_PREFETCH_INPUTS" = "1" ]; then
            cp "$SUBMIT_DIR/run_cfg.py" "$_CONDOR_SCRATCH_DIR/run_cfg.py"
            cd "$_CONDOR_SCRATCH_DIR"
            prefetch_inputs
            cd "$SUBMIT_DIR"
        fi
        runtime=$(command -v singularity || command -v apptainer || true)
        if [ -z "$runtime" ]; then
            echo "ERROR: singularity/apptainer runtime not found"
            exit 100
        fi
        export ZZ_INSIDE_EL7=1
        bind_paths=/ada_mnt,/user,/pnfs,/cvmfs,/tmp,/scratch
        if [ -d /cvmfs/grid.cern.ch/etc/grid-security ]; then
            bind_paths="$bind_paths,/cvmfs/grid.cern.ch/etc/grid-security:/etc/grid-security,/cvmfs/grid.cern.ch/etc/grid-security/vomses:/etc/vomses,/etc/pki/ca-trust"
        fi
        export APPTAINER_BINDPATH=$bind_paths
        export SINGULARITY_BINDPATH=$bind_paths
        echo "Entering EL7 container: $EL7_IMAGE"
        exec "$runtime" -s exec -B "$bind_paths" "$EL7_IMAGE" /bin/bash "$0" "$@"
    fi
fi

echo "Runtime OS:"
cat /etc/redhat-release || true

set -euo pipefail

cd "$_CONDOR_SCRATCH_DIR"
setup_cmssw_runtime || exit 110
export LD_LIBRARY_PATH="$CMSSW_BASE/lib/$SCRAM_ARCH:$CMSSW_BASE/src/JHUGenMELA/MELA/data/$SCRAM_ARCH:${LD_LIBRARY_PATH:-}"

if [ ! -f "$_CONDOR_SCRATCH_DIR/run_cfg.py" ]; then
    cp "$SUBMIT_DIR/run_cfg.py" "$_CONDOR_SCRATCH_DIR"
fi

setup_proxy || exit 108
echo "X509_USER_PROXY: ${X509_USER_PROXY:-unset}"

if [ "$ZZ_PREFETCH_INPUTS" = "1" ] && [ ! -f input_files/prefetch.done ]; then
    prefetch_inputs
fi
ZZ_BOOTSTRAP_COMPLETE=1

echo 'Running at:' $(date)
echo SUBMIT_DIR: $SUBMIT_DIR
echo path: `pwd`

jobStatus=0
attempt=1
while [ "$attempt" -le "$ZZ_RUN_MAX_ATTEMPTS" ]; do
    echo "__STATUS_LABEL__ attempt ${attempt}/${ZZ_RUN_MAX_ATTEMPTS} started at: $(date)"
    jobStatus=
    rm -f ZZ4lAnalysis.root ZZ4lAnalysis.root.recovered ZZ4lAnalysis.root.corrupted ZZ4lAnalysis.root.empty
    if [ -f "$SUBMIT_DIR/job_provenance.json" ]; then
        cp "$SUBMIT_DIR/job_provenance.json" .
        if ! python "$CMSSW_BASE/src/ZZAnalysis/AnalysisStep/python/hig25003_event_ranges.py" --metadata job_provenance.json --submitted-config "$SUBMIT_DIR/run_cfg.py" --runtime-config run_cfg.py --output source_preflight.json > source_preflight_console.txt 2>&1; then
            jobStatus=109
            cp source_preflight_console.txt log.txt
            break
        fi
    fi
    __RUN_COMMAND__
    if [ -z "$jobStatus" ]; then jobStatus=0; fi
    echo "__STATUS_LABEL__ attempt ${attempt}/${ZZ_RUN_MAX_ATTEMPTS} exit status: ${jobStatus}"
    if [ "$jobStatus" = "0" ]; then
        break
    fi
    if [ "$attempt" -ge "$ZZ_RUN_MAX_ATTEMPTS" ]; then
        break
    fi
    if is_retryable_run_failure; then
        echo "Retryable input/IO/shutdown failure detected; preparing another attempt"
        prepare_retry_attempt "$attempt"
        attempt=$((attempt + 1))
    else
        echo "Failure is not classified as retryable; not retrying"
        break
    fi
done

echo '__STATUS_LABEL__ done at: ' $(date) with exit status: $jobStatus
gzip log.txt

set +euo pipefail

export ROOT_HIST=0
if [ "$jobStatus" = "0" ]; then
    if [ -s ZZ4lAnalysis.root ]; then
        root -q -b '${CMSSW_BASE}/src/ZZAnalysis/AnalysisStep/test/prod/rootFileIntegrity.r("ZZ4lAnalysis.root")'
        rootStatus=$?
        if [ "$rootStatus" -ne 0 ]; then
            echo "ERROR: ROOT integrity check failed with status ${rootStatus}"
            jobStatus=$rootStatus
        fi
    elif [ -f  ZZ4lAnalysis.root ]; then
        echo moving away empty ZZ4lAnalysis.root file
        mv ZZ4lAnalysis.root ZZ4lAnalysis.root.empty
        jobStatus=104
    else
        echo ERROR: ZZ4lAnalysis.root file is missing
        jobStatus=105
    fi
else
    echo "Skipping ROOT integrity check because __STATUS_LABEL__ failed"
fi
echo -n $jobStatus > exitStatus.txt

if [ "$jobStatus" = "0" ] && [ -f "$SUBMIT_DIR/job_provenance.json" ]; then
    cp "$SUBMIT_DIR/job_provenance.json" .
    python "$CMSSW_BASE/src/ZZAnalysis/AnalysisStep/python/hig25003_output_validation.py" --input ZZ4lAnalysis.root --verify-config "$SUBMIT_DIR/run_cfg.py" --output output_validation.json
    validationStatus=$?
    if [ "$validationStatus" -ne 0 ]; then jobStatus=107; fi
    echo -n $jobStatus > exitStatus.txt
fi

echo "Files on node:"
ls -la

#delete mela stuff and $USER.cc
#I have no idea what $USER.cc is
rm -f br.sm1 br.sm2 ffwarn.dat input.DAT process.DAT "$USER.cc"

#delete intermediate _Skim.root files
rm -f *_Skim.root

#delete submission scripts, so that they are not copied back (which fails sometimes)
rm -f run_cfg.py batchScript.sh

echo '...done at' $(date)

# Handle transfer of output to EOS.
# As copying back of files is handled automatically by condor, it must be overridden in condor.sub
# NOTE: using the FUSE interface since eos commands do not appear to work reliably on batch (issues with permissions etc)
if [ -n "$TRANSFER_DIR" ] ; then
    p1=`dirname $SUBMIT_DIR`
    p2=`basename $p1`
    eosOutputPath=$TRANSFER_DIR/$p2/`basename $SUBMIT_DIR`
    echo "Transferring output to: "$eosOutputPath
    if ! mkdir -p "$eosOutputPath"; then
        echo "ERROR: cannot create output directory: $eosOutputPath" >&2
        jobStatus=106
    elif ! rm -f "$eosOutputPath"/ZZ4lAnalysis.root* "$eosOutputPath"/exitStatus.txt "$eosOutputPath"/exitStatus.txt.partial "$eosOutputPath"/log.txt.gz; then
        echo "ERROR: cannot clear previous output/status files: $eosOutputPath" >&2
        jobStatus=106
    else
        if [ "$jobStatus" = "0" ]; then
            cp -f ZZ4lAnalysis.root "$eosOutputPath/ZZ4lAnalysis.root.partial" && mv "$eosOutputPath/ZZ4lAnalysis.root.partial" "$eosOutputPath/ZZ4lAnalysis.root" || jobStatus=106
        else
            echo "Not transferring ZZ4lAnalysis.root because final job status is ${jobStatus}"
        fi
        shopt -s nullglob
        diagnostics=()
        for diagnostic in *.txt *.gz *.json; do
            if [ "$diagnostic" != "exitStatus.txt" ]; then
                diagnostics+=("$diagnostic")
            fi
        done
        if [ -f prefetch.log ]; then diagnostics+=(prefetch.log); fi
        if [ "${#diagnostics[@]}" -gt 0 ]; then
            cp -f "${diagnostics[@]}" "$eosOutputPath/" || jobStatus=106
        fi
        publish_exit_status "$eosOutputPath" "$jobStatus" || jobStatus=106
    fi
    if [ "$jobStatus" = "0" ]; then
        echo "...done"
    else
        echo "ERROR: output handling finished with status $jobStatus" >&2
    fi
fi

exit $jobStatus
"""
   return (script
           .replace('__REMOTE_DIR__', remoteDir)
           .replace('__PREFETCH_INPUTS__', '1' if prefetchInputs else '0')
           .replace('__PREFETCH_CACHE_DIR__', prefetchCacheDir)
           .replace('__USE_EL7_CONTAINER__', '1' if useEl7Container else '0')
           .replace('__RUN_MAX_ATTEMPTS__', str(maxRunAttempts))
           .replace('__PREFETCH_MAX_ATTEMPTS__', str(maxPrefetchAttempts))
           .replace('__RUN_COMMAND__', runCommand)
           .replace('__STATUS_LABEL__', statusLabel))


def batchScript( index, remoteDir='', prefetchInputs=False, prefetchCacheDir='', useEl7Container=True, maxRunAttempts=1, maxPrefetchAttempts=3):
   runCommand = "cmsRun run_cfg.py |& grep -v -e 'MINUIT WARNING' -e 'Second derivative zero' -e 'Negative diagonal element' -e 'added to diagonal of error matrix' > log.txt || jobStatus=$?"
   return _batchScriptBase(STORAGE.pnfs_path(remoteDir), runCommand, 'cmsRun', prefetchInputs,
                           STORAGE.pnfs_path(prefetchCacheDir), useEl7Container, maxRunAttempts, maxPrefetchAttempts)

def batchScriptNano( index, remoteDir='', useEl7Container=True, maxRunAttempts=1, maxPrefetchAttempts=3):
   '''prepare the Condor version of the batch script, to run on HTCondor'''
   runCommand = "python run_cfg.py >& log.txt || jobStatus=$?"
   return _batchScriptBase(STORAGE.pnfs_path(remoteDir), runCommand, 'job', False, '', useEl7Container, maxRunAttempts, maxPrefetchAttempts)


# Create the CONDOR submit file (one per submission).
# transferOutput = False skips the automatic CONDOR transfer of output files to the submission dir
def condorSubScript( index, mainDir, transferOutput=True) :
   '''prepare the Condor submition script'''
   script = '''
executable              = $(directory)/batchScript.sh
arguments               = {mainDir}/$(directory) $(ClusterId)$(ProcId)
output                  = log/$(ClusterId).$(ProcId).out
error                   = log/$(ClusterId).$(ProcId).err
log                     = log/$(ClusterId).log
Initialdir              = $(directory)
request_memory          = '''+str(batchManager.jobmem)+'''
request_disk            = '''+str(batchManager.jobdisk)+'''
#Possible values: longlunch, workday, tomorrow, etc.; cf. https://batchdocs.web.cern.ch/local/submit.html
+JobFlavour             = "'''+batchManager.jobflavour+'''"
{requirements}
x509userproxy           = {home}/x509up_u{uid}

{transfer}
'''   
   if transferOutput == True :
       transfer='''should_transfer_files   = YES
when_to_transfer_output = ON_EXIT
transfer_output_files   = ZZ4lAnalysis.root,exitStatus.txt,log.txt.gz'''
   else:
       transfer='transfer_output_files   = ""'       

   release=open('/etc/redhat-release','r').read()
   scram_arch = os.environ.get("SCRAM_ARCH", "")
   req = ""
   # CMSSW_10_X/slc7 releases need an EL7 runtime when submitted from newer hosts.
   if getattr(batchManager, "useEl7Container", False):
       req = "MY.SingularityImage = \"/cvmfs/unpacked.cern.ch/gitlab-registry.cern.ch/cms-cat/cmssw-lxplus/cmssw-el7-lxplus:latest/\"\nrequirements = (HasSingularity =?= true)"
   elif scram_arch.startswith("slc7") and not "release 7" in release:
       req = "MY.SingularityImage = \"/cvmfs/unpacked.cern.ch/gitlab-registry.cern.ch/cms-cat/cmssw-lxplus/cmssw-el7-lxplus:latest/\"\nrequirements = (HasSingularity =?= true)"
   elif "release 8" in release: #use a Singularity container
       req = "MY.WantOS = \"el8\""
   elif "release 9" in release:
       req = "requirements = (OpSysAndVer =?= \"AlmaLinux9\")"    

   return script.format(home=os.path.expanduser("~"), uid=os.getuid(), mainDir=mainDir, transfer=transfer, requirements=req)

            
class MyBatchManager:
    '''Batch manager specific to cmsRun processes.''' 

    def __init__(self):        
        # define options and arguments ====================================
        self.parser_ = OptionParser()
        self.parser_.add_option("-o", "--output-dir", dest="outputDir",
                                help="Name of the local output directory for your jobs. This directory will be created automatically.",
                                default=None)

        self.parser_.add_option("-f", "--force", action="store_true",
                                dest="force", default=False,
                                help="Don't ask any questions, just over-write")

        self.parser_.add_option("-n", "--negate", action="store_true",
                                dest="negate", default=False,
                                help="create jobs, but does not submit the jobs.")

        self.parser_.add_option("-q", "--queue", dest="jobflavour",
                                help="Max duration (the shorter, the quicker the job will start.Default: 'tomorrow' for mini; 'longlunch' for nano.  Cf. https://batchdocs.web.cern.ch/local/submit.html",
                                default=None) # default set below

        self.parser_.add_option("-m", "--mem", dest="jobmem",
                                help="Requested memory (smaller = more nodes available ). Use 0 for no request",
                                default=None)# default set below

        self.parser_.add_option("-k", "--disk", dest="jobdisk",
                                help="Requested scratch disk. Use larger values when local input prefetch is enabled.",
                                default=None)# default set below

        self.parser_.add_option("--robust", action="store_true",
                                dest="robust", default=False,
                                help="Use local MiniAOD prefetch, 8000M memory, 30000M disk, and EL7 runtime wrapping when needed.")

        self.parser_.add_option("--prefetch-inputs", action="store_true",
                                dest="prefetchInputs", default=None,
                                help="Copy miniAOD inputs to Condor scratch before running cmsRun, then override process.source.fileNames to local file: paths.")

        self.parser_.add_option("--no-prefetch-inputs", action="store_false",
                                dest="prefetchInputs",
                                help="Disable local input prefetch even in robust mode.")

        self.parser_.add_option("--prefetch-cache-dir", dest="prefetchCacheDir",
                                help="Optional directory containing prefetched input ROOT files plus .complete markers; used before remote xrdcp.",
                                default="")

        self.parser_.add_option("--run-attempts", dest="runAttempts",
                                help="Maximum attempts inside one batch job for retryable input/IO/shutdown failures. Default: 2 in robust miniAOD mode, otherwise 1.",
                                default=None)

        self.parser_.add_option("--events-per-job", type="int", default=0,
                                help="Split each MiniAOD file into exact bounded event ranges.")
        self.parser_.add_option("--event-counts", default=None,
                                help="Verified counts: legacy integer map for MC, or schema 2 raw/eligible source-bound records (required for Data).")
        self.parser_.add_option("--hig25003-systematics", action="store_true", default=False,
                                help="Save same-event HIG25003 jet/MELA variations and raw generator weights on MC.")

        self.parser_.add_option("--el7-container", action="store_true",
                                dest="useEl7Container", default=None,
                                help="Force the generated EL7 wrapper.")

        self.parser_.add_option("--no-el7-container", action="store_false",
                                dest="useEl7Container",
                                help="Disable the generated EL7 wrapper. Only use this if the worker OS already matches SCRAM_ARCH.")

        self.parser_.add_option("-p", "--pdf", dest="PDFstep",
                                help="Step of PDF systematic uncertainty evaluation. It could be 1 or 2.",
                                default=0)
       
        self.parser_.add_option("-s", "--secondary-input-dir", dest="secondaryInputDir",
                                help="Name of the local input directory for your PDF jobs",
                                default=None)

        self.parser_.add_option("-i", "--input", dest="cfgFileName",
                                help="input cfg",
                                default="analyzer_Run2.py")

        self.parser_.add_option("-d", "--debug", action="store_true",
                                dest="verbose",default =False,
                                help="Activate verbose output",)

        self.parser_.add_option("-t", "--transfer", dest="transferPath",
                                default="",
                                help="full path of transfer area to copy output files, in the respective PROD/Chunk subfolders. Supported prefixes: /eos/user/ and /pnfs/iihe/cms/store/user/. Note that log files will still be sent back to the submission folder.",)


        (self.options_,self.args_) = self.parser_.parse_args()
        if self.options_.events_per_job < 0:
            self.parser_.error("--events-per-job must be positive")
        if bool(self.options_.events_per_job) != bool(self.options_.event_counts):
            self.parser_.error("--events-per-job and --event-counts must be supplied together")
        if self.options_.events_per_job and int(self.options_.PDFstep):
            self.parser_.error("Event-range splitting is only supported for the nominal MiniAOD workflow")
        if self.options_.hig25003_systematics and (not self.options_.events_per_job or self.options_.events_per_job > 10000):
            self.parser_.error("--hig25003-systematics requires verified event ranges of at most 10000 events")


        if ( len(self.args_)!=1) :
            print("Please specify sample.csv file to be used.\n")
            sys.exit(1)
             
        csvfile = self.args_[0]

        if (os.path.exists(csvfile) == False ):
            print("File", csvfile, "does not exist; please specify a valid one.\n")
            sys.exit(1)

        # Handle output directory
        outputDir = self.options_.outputDir
        if outputDir==None:
#             today = date.today()
#             outputDir = 'OutCmsBatch_%s' % today.strftime("%d%h%y_%H%M")
            gitrevision = subprocess.check_output(['git', "rev-parse", "--short", "HEAD"]) #revision of the git area where the command is exectuted
            outputDir = "PROD_" + csvfile.replace('.csv','') + "_"+gitrevision.rstrip()
            print('output directory not specified, using %s' % outputDir)
        self.outputDir_ = os.path.abspath(outputDir)
        self.workingDir = str(self.outputDir_)
        if( os.path.isdir(self.outputDir_) == True ):
            inputyn = ''
            if not self.options_.force:
                while inputyn != 'y' and inputyn != 'n':
                    inputyn = input( 'The directory ' + self.outputDir_ + ' exists. Are you sure you want to continue? its contents will be overwritten [y/n] ' )
            if inputyn == 'n':
                sys.exit(1)
            else:
                os.system( 'rm -rf ' + self.outputDir_)
        print('Job folder: %s' % self.outputDir_)
        self.mkdir( self.outputDir_ )
        with open(os.path.join(self.outputDir_, ".gitignore"), "w") as f:
            f.write("**/*\n")

        #FIXME check this???
        if not self.options_.secondaryInputDir == None:
            self.secondaryInputDir_ = os.path.abspath(self.options_.secondaryInputDir) + '/AAAOK/'
        else: 
            self.secondaryInputDir_ = None

        # Handle optional EOS transfer
        self.eosTransferPath=STORAGE.pnfs_path(self.options_.transferPath)
        if self.eosTransferPath!="":
            # Check that the specified path is legal.
            allowed_transfer_prefixes = ('/eos/user/', '/pnfs/iihe/cms/store/user/')
            if not self.eosTransferPath.startswith(allowed_transfer_prefixes):
                print('Invalid path for -t:', self.eosTransferPath, ': only paths on /eos/user/ or /pnfs/iihe/cms/store/user/ are supported')
                sys.exit(4)
            #Check that the specified path is accessible
            ret = os.system('mkdir -p '+ self.eosTransferPath)
            if( ret != 0 ):
                print('Cannot create transfer directory: ', self.eosTransferPath)
                sys.exit(4)
            #Create a link to transfer folder
            ret = os.system('ln -s ' + self.eosTransferPath + " " + self.outputDir_ + "/transferPath")

        # Default values for the following are set later, depending on mini/nano
        self.jobmem = None 
        self.jobdisk = None
        self.jobflavour = None 
        self.prefetchInputs = False
        self.useEl7Container = None
        self.runAttempts = None

    def mkdir( self, dirname ):
       mkdir = 'mkdir -p %s' % dirname
       ret = os.system( mkdir )
       if( ret != 0 ):
         print('please remove or rename directory: ', dirname)
         sys.exit(4)
    
    

       
    def PrepareJobs(self, listOfValues, listOfDirNames=None):
        print('PREPARING JOBS ======== ')
        self.listOfJobs_ = []

        if listOfDirNames is None:
            for value in listOfValues:
                self.PrepareJob( value )
        else:
            for value, name in zip( listOfValues, listOfDirNames):
                self.PrepareJob( value, name )
        if batchManager.options_.verbose:
            print("list of jobs:")
            pp = pprint.PrettyPrinter(indent=4)
            pp.pprint( self.listOfJobs_)

        condorscriptFileName = os.path.join(self.outputDir_, 'condor.sub')
        with open(condorscriptFileName,'w') as condorscriptFile:
            condorscriptFile.write(condorSubScript(value, self.outputDir_,(self.eosTransferPath=="")))

    def PrepareJob( self, value, dirname=None):
       '''Prepare a job for a given value.
       
       calls PrepareJobUser, which should be overloaded by the user.
       '''
       print('---PrepareJob N: ', value,  ' name: ', dirname)

       # Set requirements
       inputType='miniAOD'
       if 'nanoaod' in (splitComponents[value].files)[0].lower() :
           inputType='nanoAOD'
       if self.jobmem == None:
           if batchManager.options_.jobmem != None :
               self.jobmem = batchManager.options_.jobmem
           elif batchManager.options_.robust and inputType == 'miniAOD' :
               self.jobmem = '8000M'
           else :
               if inputType == 'miniAOD' :
                   self.jobmem = '4000M'
               else :
                   self.jobmem = '3000M'

       if self.prefetchInputs == False:
           if batchManager.options_.prefetchInputs != None:
               self.prefetchInputs = bool(batchManager.options_.prefetchInputs)
           else:
               self.prefetchInputs = bool(batchManager.options_.robust and inputType == 'miniAOD')

       if self.jobdisk == None:
           if batchManager.options_.jobdisk != None:
               self.jobdisk = batchManager.options_.jobdisk
           elif self.prefetchInputs and inputType == 'miniAOD':
               self.jobdisk = '30000M'
           elif inputType == 'miniAOD':
               self.jobdisk = '20000M'
           else:
               self.jobdisk = '10000M'

       if self.useEl7Container == None:
           if batchManager.options_.useEl7Container != None:
               self.useEl7Container = bool(batchManager.options_.useEl7Container)
           else:
               self.useEl7Container = os.environ.get("SCRAM_ARCH", "").startswith("slc7")

       if self.jobflavour == None:
           if batchManager.options_.jobflavour != None:
               self.jobflavour = batchManager.options_.jobflavour
           else :
               if inputType == 'miniAOD' :
                   self.jobflavour = 'tomorrow'
               else :
                   self.jobflavour = 'tomorrow'

       if self.runAttempts == None:
           if batchManager.options_.runAttempts != None:
               self.runAttempts = int(batchManager.options_.runAttempts)
           elif batchManager.options_.robust and inputType == 'miniAOD':
               self.runAttempts = 2
           else:
               self.runAttempts = 1
           
       dname = dirname
       if dname  is None:
           dname = 'Job_{value}'.format( value=value )
       jobDir = '/'.join( [self.outputDir_, dname])
       self.mkdir( jobDir )
       self.mkdir( jobDir + '/log' )
       self.listOfJobs_.append( jobDir )
       if not self.secondaryInputDir_ == None: self.inputPDFDir_ = '/'.join( [self.secondaryInputDir_, dname])

       if dirname.endswith('Chunk0'):
           self.PrepareJobUserTemplate( jobDir, value, inputType)
       self.PrepareJobUserFromTemplate(jobDir, value, inputType)

    def PrepareJobUserFromTemplate(self, jobDir, value, inputType="miniAOD"):
        scriptFileName = jobDir+'/batchScript.sh'
        scriptFile = open(scriptFileName,'w')
        if inputType=="miniAOD" :
            scriptFile.write( batchScript( value, self.eosTransferPath, self.prefetchInputs, self.options_.prefetchCacheDir, self.useEl7Container, self.runAttempts ) )
        elif inputType=="nanoAOD":
            scriptFile.write( batchScriptNano( value, self.eosTransferPath, self.useEl7Container, self.runAttempts ) )
        scriptFile.close()
        os.system('chmod +x %s' % scriptFileName)
        template_name = splitComponents[value].samplename + 'run_template_cfg.py'

#       working_dir = os.path.dirname(self.outputDir_)


        template_file_name = '%s/%s'%(self.outputDir_, template_name) #splitComponents[value].samplename + '_run_template_cfg.py' 
#        shutil.copyfile(template_file_name, '%s/run_cfg.py'%jobDir)  
        new_job_path = '%s/run_cfg.py'%jobDir
        files = splitComponents[value].files 
        files = ["'%s'"%f for f in files]
        files = ', '.join(files)
        with open(new_job_path, 'w') as new_job_cfg :
            with open(template_file_name) as f:
                for line in f :
                    if line.find('REPLACE')  > 1 :
                        actual_source_string = ""
                        if inputType=="miniAOD" :
                            actual_source_string = "fileNames = cms.untracked.vstring(%s),\n"%files
                        elif inputType=="nanoAOD" :
                            actual_source_string = 'setConf("fileNames",%s)\n'%splitComponents[value].files
                        line = actual_source_string
                    new_job_cfg.write(line)
            if hasattr(splitComponents[value], "maxEvents"):
                new_job_cfg.write("\nprocess.maxEvents.input = cms.untracked.int32(%d)\n" % splitComponents[value].maxEvents)
                new_job_cfg.write("process.source.skipEvents = cms.untracked.uint32(%d)\n" % splitComponents[value].skipEvents)
        component = splitComponents[value]
        if hasattr(component, "maxEvents"):
            with open(new_job_path, "rb") as handle:
                digest = hashlib.sha256(handle.read()).hexdigest()
            settings = getattr(component, "variables", {})
            if not hasattr(self, "runtime_libraries"):
                base = os.environ["CMSSW_BASE"]
                architecture = os.environ["SCRAM_ARCH"]
                libraries = [os.path.join(base, "lib", architecture, name) for name in
                             ("libJHUGenMELAMELA.so", "libMelaAnalyticsGenericMEComputer.so",
                              "libCommonLHEToolsLHEHandler.so",
                              "pluginZZAnalysisAnalysisStepPlugins.so", "pluginZZAnalysisAnalysisStepTestNtupleFactories.so")]
                libraries.append(os.path.join(base, "src/JHUGenMELA/MELA/data", architecture, "libmcfm_711.so"))
                self.runtime_libraries = {}
                for library in libraries:
                    with open(library, "rb") as handle:
                        self.runtime_libraries[library] = hashlib.sha256(handle.read()).hexdigest()
            has_gg_an = any("LHEProbabilities_GG_" in fragment and "_AN_" in fragment
                            for fragment in getattr(component, "pyFragments", []))
            metadata = dict(schema_version=1, job=component.name, sample=component.samplename,
                            input_file=component.files[0], first_event=component.skipEvents,
                            event_count=component.maxEvents, config_sha256=digest,
                            runtime_libraries=self.runtime_libraries,
                            input_event_count=component.inputEventCount,
                            require_raw_lhe=bool(settings.get("STORE_LHE_RAW_WEIGHTS", False)),
                            require_pinned_mela=any("RecoProbabilities_HIG25003.py" == fragment for fragment in getattr(component, "pyFragments", [])),
                            lhe_model="GG_AN" if has_gg_an else "none", require_gg_auxiliaries=has_gg_an,
                            nominal_template_basis="T0,TL,TL2,TQ,TQ2,TLQ" if has_gg_an else "none",
                            required_trees=["ZZTree", "CRZLTree", "CRZLLTree"] if settings.get("PROCESS_CR", False) else ["ZZTree"])
            if settings.get(hig25003_systematics.SETTING):
                metadata["ntuple_systematics_profile"] = settings[hig25003_systematics.SETTING]
            if settings.get("HIG25003_HWW_NORMALIZATION"):
                metadata.update(hww_production_metadata(component.samplename, dict(
                    dataset=component.dataset, crossSection=component.xsec, BR=1., **{"::variables": settings})))
            if getattr(component, "sourceCountRecord", None):
                if not self.prefetchInputs:
                    raise ValueError("Schema 2 source counts require --prefetch-inputs for worker input checksum validation")
                metadata.update(component.sourceCountRecord)
                metadata["schema_version"] = 2
                EVENT_RANGES.validate_config(metadata, new_job_path)
            with open(os.path.join(jobDir, "job_provenance.json"), "w") as handle:
                json.dump(metadata, handle, indent=2, sort_keys=True)
 
    def PrepareJobUserTemplate(self, jobDir, value, inputType="miniAOD" ):
       '''Prepare one job. This function is called by the base class.'''

       #prepare the batch script
       scriptFileName = jobDir+'/batchScript.sh'
       scriptFile = open(scriptFileName,'w')
       scriptFile.write( batchScript( value, '', self.prefetchInputs, self.options_.prefetchCacheDir, self.useEl7Container, self.runAttempts ) )
       scriptFile.close()
       os.system('chmod +x %s' % scriptFileName)
       
       variables = splitComponents[value].variables
       pyFragments = splitComponents[value].pyFragments
       if hig25003_systematics.configure(variables, pyFragments, getattr(self.options_, "hig25003_systematics", False)):
           if inputType != "miniAOD" or not hasattr(splitComponents[value], "maxEvents"):
               raise ValueError("The HIG25003 variation profile requires bounded MiniAOD input")
       
       variables['IsMC'] = True
       if 'PD' in variables and not variables['PD'] == '': variables['IsMC'] = False
       #else: variables['PD'] = ""

       if batchManager.options_.verbose:
           print('value ',value)
           print('scv ',splitComponents[value].name)
       
       variables['SAMPLENAME'] = splitComponents[value].samplename
       variables['XSEC'] = splitComponents[value].xsec 
       #variables = {'IsMC':IsMC, 'PD':PD, 'MCFILTER':MCFILTER, 'SUPERMELA_MASS':SUPERMELA_MASS, 'SAMPLENAME':SAMPLENAME, 'XSEC':XSEC, 'SKIM_REQUIRED':SKIM_REQUIRED}

       template_name = variables['SAMPLENAME'] + 'run_template_cfg.py'
       print('\tSaving template as %s/%s'%(os.path.basename(self.outputDir_), template_name))
       print("\tParameters: ", variables)
       print('\tpyFragments: ',splitComponents[value].pyFragments)
#       print('jobDir=',jobDir)

       cfgFile = open('%s/%s'%(self.outputDir_, template_name),'w')

       if inputType=="miniAOD" : 
           execfile(cfgFileName,variables)
       
           process = variables.get('process') 
           process.source = splitComponents[value].source
           process.source.fileNames = cms.untracked.vstring('REPLACE_WITH_FILES') # splitComponents[value].files

           for fragment in pyFragments:
               execfile('pyFragments/{0:s}'.format(fragment),variables)
               
           # PDF step 1 case: create also a snippet to be used later in step 2 phase
           if splitComponents[value].pdfstep == 1:
               cfgSnippetPDFStep2 = open(jobDir+'/inputForPDFstep2.py','w')
               cfgSnippetPDFStep2.write('process.source.fileNames = ["file:{0:s}/{1:s}"]\n'.format(self.outputDir_+'/AAAOK'+jobDir.replace(self.outputDir_,''), process.weightout.fileName.value()))
               cfgSnippetPDFStep2.write('process.source.secondaryFileNames = [')
               for item in splitComponents[value].files: cfgSnippetPDFStep2.write("'%s',\n" % item)
               cfgSnippetPDFStep2.write(']')
               cfgSnippetPDFStep2.write( '\n' )
               cfgSnippetPDFStep2.close()


           cfgFile.write( process.dumpPython() )
           cfgFile.write( '\n' )

           del process

           if splitComponents[value].pdfstep == 2:               
               cfgSnippetPDFStep2 = open(self.inputPDFDir_+'/inputForPDFstep2.py','r')
               shutil.copyfileobj(cfgSnippetPDFStep2,cfgFile)
               cfgSnippetPDFStep2.close()


       elif inputType=="nanoAOD" :
            cfgFile.write('from ZZAnalysis.NanoAnalysis.tools import setConf\n')
            for var in variables.keys():
                val = variables[var]
                if type(val) == str :
                    pval = '"'+val+'"'
                else : pval = str(val)
                cfgFile.write('setConf("'+var+'",'+pval+')\n')
            cfgFile.write('setConf("files",REPLACE_WITH_FILES)\n')
            cfgFile.write('from ZZAnalysis.NanoAnalysis.nanoZZ4lAnalysis import *\n')
            cfgFile.write('p.run()\n')
       
       cfgFile.close()


class Component(object):

    def __init__(self, name, prefix, dataset, pattern, splitFactor, variables, pyFragments, xsec, BR, pdfstep, cfgFileName=""):
        self.name = name
        self.samplename = name
        self.dataset = dataset
        print("checking "+self.name)

        if prefix=="source.fileNames" : #take the files that are specified in the process.source.fileNames in the input .py
            handle = open(cfgFileName, 'r')
            cfo = imp.load_source("pycfg", cfgFileName, handle)
            handle.close()
            self.source = copy.deepcopy(cfo.process.source)
            self.files = copy.deepcopy(cfo.process.source.fileNames)
            
        else : # Query dbs, eos, etc. to get the file list
            self.source = datasetToSource( prefix, dataset, pattern)
            self.files = self.source.fileNames
        if len(self.files)==0 :
            sys.exit("ERROR: no input files found")
        self.splitFactor = int(splitFactor)
        self.variables = variables
        self.pyFragments = pyFragments
        self.xsec = float(xsec)*float(BR)
        self.pdfstep = int(pdfstep)
        if self.pdfstep <0 or self.pdfstep>2:
            print("Unknown PDF step", pdfstep)
            sys.exit(1)
        
        
      
if __name__ == '__main__':
    batchManager = MyBatchManager()
    
    cfgFileName = batchManager.options_.cfgFileName # This is the python job config.
    sampleCSV  = batchManager.args_[0]            # This is the csv file with samples to be analyzed./

    components = []
    sampleDB = readSampleDB(sampleCSV)
    for sample, settings in sampleDB.iteritems():
        if checkBool(settings['execute']):
            configure_sample_systematics(settings, batchManager.options_.hig25003_systematics)
            if "HIG25003" in os.path.basename(sampleCSV):
                validate_hig25003_sample(sample, settings)
            pdfstep = batchManager.options_.PDFstep
            components.append(Component(sample, settings['prefix'], settings['dataset'], settings['pattern'], settings['splitLevel'], settings['::variables'],settings['::pyFragments'],settings['crossSection'], settings['BR'], pdfstep,cfgFileName)) #FIXME-RB not bool(settings['pdf']))) #settings['pdf'] used here as full sel, without cuts.
    

    eventCounts = None
    if batchManager.options_.event_counts:
        with open(batchManager.options_.event_counts) as countsFile:
            eventCounts = json.load(countsFile)
        EVENT_RANGES.count_entries(eventCounts)
    if "HIG25003" in os.path.basename(sampleCSV) and not batchManager.options_.events_per_job:
        if any(not any("MaxEvents" in fragment for fragment in comp.pyFragments) for comp in components):
            raise ValueError("HIG25003 production requires --events-per-job and verified --event-counts; an event cap alone is not a complete production")
    if "HIG25003" in os.path.basename(sampleCSV) and batchManager.options_.events_per_job > 10000:
        raise ValueError("HIG25003 production is restricted to validated ranges of at most 10000 events")
    splitComponents = split(components, batchManager.options_.events_per_job, eventCounts)
    if not splitComponents:
        raise ValueError("No nonempty input event ranges were found")
    if eventCounts is not None:
        with open(os.path.join(batchManager.outputDir_, "event_counts.json"), "w") as handle:
            json.dump(eventCounts, handle, indent=2, sort_keys=True)
        with open(os.path.join(batchManager.outputDir_, "production_inputs.json"), "w") as handle:
            json.dump([dict(sample=component.samplename, input_file=filename) for component in components for filename in component.files],
                      handle, indent=2, sort_keys=True)
        ranges = [dict(job=comp.name, sample=comp.samplename, input_file=comp.files[0],
                       first_event=comp.skipEvents, event_count=comp.maxEvents) for comp in splitComponents]
        with open(os.path.join(batchManager.outputDir_, "event_ranges.json"), "w") as rangesFile:
            json.dump(ranges, rangesFile, indent=2, sort_keys=True)

    listOfValues = range(0, len(splitComponents))
    listOfNames = [comp.name for comp in splitComponents]

    batchManager.PrepareJobs( listOfValues, listOfNames )
    if eventCounts is not None:
        completed_ranges = []
        for component in splitComponents:
            with open(os.path.join(batchManager.outputDir_, component.name, "job_provenance.json")) as handle:
                completed_ranges.append(json.load(handle))
        with open(os.path.join(batchManager.outputDir_, "event_ranges.json"), "w") as handle:
            json.dump(completed_ranges, handle, indent=2, sort_keys=True)

    waitingTime = 0.05
#FIXME to be implemented; should check batchManager.options_.negate; can simply call resubmit.csh
#batchManager.SubmitJobs( waitingTime )
