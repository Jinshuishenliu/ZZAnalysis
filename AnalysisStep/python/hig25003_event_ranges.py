from __future__ import print_function

import ast
import datetime
import hashlib
import json
import numbers
import os
import re
import zlib

try:
    STRING_TYPES = (basestring,)
except NameError:
    STRING_TYPES = (str,)


COUNT_FIELDS = ("is_data", "raw_event_count", "source_eligible_event_count",
                "source_config_sha256", "input_adler32", "input_size_bytes",
                "count_evidence_path", "count_evidence_sha256",
                "source_reference_config", "source_reference_config_sha256")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def file_hash(path):
    checksum = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1048576), b""):
            checksum.update(block)
    return checksum.hexdigest()


def integer(value, minimum=0):
    return isinstance(value, numbers.Integral) and not isinstance(value, bool) and value >= minimum


def attribute(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return attribute(node.value) + "." + node.attr
    raise ValueError("Unsupported source configuration expression")


def expression(node):
    if isinstance(node, ast.Call):
        require(not getattr(node, "starargs", None) and not getattr(node, "kwargs", None), "Dynamic source arguments")
        require(all(keyword.arg is not None for keyword in node.keywords), "Dynamic source keywords")
        return dict(call=attribute(node.func), args=[expression(value) for value in node.args],
                    keywords=dict((keyword.arg, expression(keyword.value)) for keyword in node.keywords))
    if isinstance(node, (ast.List, ast.Tuple)):
        return [expression(value) for value in node.elts]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -expression(node.operand)
    value = ast.literal_eval(node)
    require(not isinstance(value, STRING_TYPES) or isinstance(value, str),
            "CMSSW Python2 source parameters require byte strings, not unicode literals")
    return value


def parameter_value(parameter):
    require(isinstance(parameter, dict) and len(parameter["args"]) == 1, "Expected scalar CMS parameter")
    return parameter["args"][0]


def source_references(node):
    for child in ast.walk(node):
        if not isinstance(child, ast.Attribute):
            continue
        try:
            name = attribute(child)
        except ValueError:
            continue
        if name in ("process.source", "process.maxEvents") or name.startswith(("process.source.", "process.maxEvents.")):
            return True
    return False


def source_contract(path):
    with open(path) as handle:
        module = ast.parse(handle.read())
    source = None
    maximum = None
    for node in module.body:
        if source_references(node):
            require(isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Attribute) and not source_references(node.value),
                    "Unsupported dynamic source/maxEvents modification; use a static dumped configuration")
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, (ast.Attribute, ast.Name)):
                continue
            name = attribute(target)
            if name == "process.source":
                require(source is None, "Multiple PoolSource definitions")
                source = expression(node.value)
            elif name.startswith("process.source."):
                require(source is not None and name.count(".") == 2, "Unsupported source override")
                source["keywords"][name.split(".")[-1]] = expression(node.value)
            elif name == "process.maxEvents":
                maximum = parameter_value(expression(node.value)["keywords"]["input"])
            elif name == "process.maxEvents.input":
                maximum = parameter_value(expression(node.value))
    require(source and source["call"] == "cms.Source" and source["args"] == ["PoolSource"], "Expected static PoolSource")
    parameters = dict(source["keywords"])
    filenames = parameters.pop("fileNames")["args"]
    if len(filenames) == 1 and isinstance(filenames[0], list):
        filenames = filenames[0]
    offset = parameter_value(parameters.pop("skipEvents")) if "skipEvents" in parameters else 0
    require(integer(offset), "Invalid source skipEvents")
    payload = dict(source_type="PoolSource", parameters=parameters)
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")).hexdigest()
    mask = parameters.get("lumisToProcess", {}).get("args", [])
    if len(mask) == 1 and isinstance(mask[0], list):
        mask = mask[0]
    return dict(source_config_sha256=digest, input_files=filenames, first_event=offset, event_count=maximum,
                has_json=bool(mask))


def validate_count_record(record):
    require(isinstance(record, dict) and all(field in record for field in COUNT_FIELDS), "Incomplete typed source count")
    require(isinstance(record["is_data"], bool), "Invalid is_data")
    require(integer(record["raw_event_count"]) and integer(record["source_eligible_event_count"]), "Invalid raw/eligible count")
    require(record["source_eligible_event_count"] <= record["raw_event_count"], "Eligible count exceeds raw count")
    require(integer(record["input_size_bytes"], 1), "Invalid input size")
    for field in ("source_config_sha256", "count_evidence_sha256", "source_reference_config_sha256"):
        require(isinstance(record[field], STRING_TYPES) and re.match(r"^[0-9a-f]{64}$", record[field]), "Invalid " + field)
    require(isinstance(record["input_adler32"], STRING_TYPES)
            and re.match(r"^[0-9a-f]{8}$", record["input_adler32"]) is not None, "Invalid input Adler-32")
    return record


def count_entries(manifest):
    require(isinstance(manifest, dict), "Event counts must be a JSON object")
    if "schema_version" in manifest:
        require(integer(manifest["schema_version"], 1), "Count schema must be an integer")
    if manifest.get("schema_version") == 2:
        require(isinstance(manifest.get("files"), dict), "Missing typed file counts")
        for record in manifest["files"].values():
            validate_count_record(record)
        return manifest["files"]
    require("schema_version" not in manifest, "Unsupported event-count schema")
    return manifest


def source_count(manifest, filename, is_data=False):
    require(isinstance(manifest, dict), "Event counts must be a JSON object")
    if "schema_version" in manifest:
        require(integer(manifest["schema_version"], 1), "Count schema must be an integer")
    require(manifest.get("schema_version") in (None, 2), "Unsupported event-count schema")
    entries = manifest.get("files") if manifest.get("schema_version") == 2 else manifest
    require(isinstance(entries, dict), "Missing file counts")
    require(is_data or "/store/data/" not in filename, "Data LFN requires explicit Data/source-eligible semantics")
    require(filename in entries, "Missing verified event count for " + filename)
    record = entries[filename]
    if isinstance(record, dict):
        require(manifest.get("schema_version") == 2, "Typed counts require schema 2 manifest")
        validate_count_record(record)
        require(record["is_data"] == is_data, "Data/MC count classification mismatch")
        return record["source_eligible_event_count"], dict((field, record[field]) for field in COUNT_FIELDS)
    require(manifest.get("schema_version") != 2, "Schema 2 requires typed counts")
    require(not is_data, "Data event ranges require schema 2 raw/eligible counts bound to the source configuration")
    require(integer(record), "Invalid event count for " + filename)
    return record, None


def verify_count_evidence(filename, record):
    validate_count_record(record)
    require(file_hash(record["count_evidence_path"]) == record["count_evidence_sha256"], "Source-count evidence changed")
    require(file_hash(record["source_reference_config"]) == record["source_reference_config_sha256"], "Source reference configuration changed")
    contract = source_contract(record["source_reference_config"])
    require(contract["source_config_sha256"] == record["source_config_sha256"], "Count source fingerprint mismatch")
    require(contract["input_files"] == [filename] and (not record["is_data"] or contract["has_json"]), "Wrong reference input/JSON")
    with open(record["count_evidence_path"]) as handle:
        proof = json.load(handle)
    require(proof.get("status") == "PASS_SOURCE_SPLITTING_ONLY" and proof.get("count_semantics") == "post_JSON_eligible_PoolSource_events",
            "Unsupported/unverified source-count evidence")
    matches = [row for row in proof.get("files", []) if row["input_file"] == filename]
    require(len(matches) == 1, "Missing/repeated source-count proof input")
    row = matches[0]
    for field in ("raw_event_count", "source_eligible_event_count", "input_adler32"):
        require(row[field] == record[field], "Source-count proof mismatch: " + field)
    require(row["original_analysis_config_sha256"] == record["source_reference_config_sha256"], "Wrong count reference config")


def validate_range_record(metadata):
    require(integer(metadata.get("schema_version"), 1) and metadata["schema_version"] in (1, 2), "Unsupported job provenance schema")
    if metadata["schema_version"] == 1:
        require(not any(field in metadata for field in COUNT_FIELDS), "Typed counts require schema 2 provenance")
        return metadata.get("input_event_count")
    validate_count_record(metadata)
    require(metadata.get("input_event_count") == metadata["raw_event_count"], "input_event_count must retain the raw count")
    require(integer(metadata.get("first_event")) and integer(metadata.get("event_count"), 1), "Invalid eligible event range")
    require(metadata["first_event"] + metadata["event_count"] <= metadata["source_eligible_event_count"], "Range exceeds eligible source length")
    return metadata["source_eligible_event_count"]


def validate_config(metadata, path):
    require(file_hash(path) == metadata["config_sha256"], "Submitted configuration hash changed")
    if metadata["schema_version"] == 2:
        validate_range_record(metadata)
        contract = source_contract(path)
        require(contract["source_config_sha256"] == metadata["source_config_sha256"], "Submitted JSON/source differs from count evidence")
        require(contract["input_files"] == [metadata["input_file"]], "Submitted input differs from count evidence")
        require((contract["first_event"], contract["event_count"]) == (metadata["first_event"], metadata["event_count"]), "Submitted range differs from provenance")
        require(not metadata["is_data"] or contract["has_json"], "Data source has no JSON")


def validate_worker_input(metadata, path):
    validate_range_record(metadata)
    contract = source_contract(path)
    require(contract["source_config_sha256"] == metadata["source_config_sha256"], "Runtime source/JSON changed")
    require((contract["first_event"], contract["event_count"]) == (metadata["first_event"], metadata["event_count"]), "Runtime range changed")
    require(len(contract["input_files"]) == 1 and contract["input_files"][0].startswith("file:"), "Schema 2 requires one prefetched input")
    local = contract["input_files"][0][5:]
    require(os.path.getsize(local) == metadata["input_size_bytes"], "Prefetched input size differs from count evidence")
    checksum = 1
    with open(local, "rb") as handle:
        for block in iter(lambda: handle.read(1048576), b""):
            checksum = zlib.adler32(block, checksum)
    require("%08x" % (checksum & 0xffffffff) == metadata["input_adler32"], "Prefetched input checksum differs from count evidence")


def source_preflight(metadata_path, submitted_config, runtime_config):
    with open(metadata_path) as handle:
        metadata = json.load(handle)
    validate_range_record(metadata)
    validate_config(metadata, submitted_config)
    result = dict(status="NOT_REQUIRED_SCHEMA1", metadata_sha256=file_hash(metadata_path),
                  submitted_config_sha256=metadata["config_sha256"], runtime_config_sha256=file_hash(runtime_config),
                  checked_at_utc=datetime.datetime.utcnow().isoformat() + "Z")
    if metadata["schema_version"] == 2:
        verify_count_evidence(metadata["input_file"], metadata)
        validate_worker_input(metadata, runtime_config)
        result.update(status="PASS", source_config_sha256=metadata["source_config_sha256"],
                      input_adler32=metadata["input_adler32"], input_size_bytes=metadata["input_size_bytes"],
                      prefetched_input_checksum_verified=True)
    return result


def validate_preflight_receipt(metadata_path, receipt, runtime_config=None):
    with open(metadata_path) as handle:
        metadata = json.load(handle)
    require(receipt.get("status") == "PASS" and receipt.get("prefetched_input_checksum_verified") is True,
            "Missing successful before-cmsRun source preflight")
    require(receipt.get("metadata_sha256") == file_hash(metadata_path), "Stale preflight metadata")
    require(receipt.get("submitted_config_sha256") == metadata["config_sha256"], "Stale preflight submitted config")
    for field in ("source_config_sha256", "input_adler32", "input_size_bytes"):
        require(receipt.get(field) == metadata[field], "Stale preflight " + field)
    if runtime_config is not None:
        require(receipt.get("runtime_config_sha256") == file_hash(runtime_config), "Runtime configuration changed after preflight")


def verify_group_coverage(items):
    require(bool(items), "Empty range group")
    lengths = [validate_range_record(item) for item in items]
    require(all(value == lengths[0] for value in lengths) and integer(lengths[0]), "Inconsistent source counts")
    typed = [item["schema_version"] == 2 for item in items]
    require(all(typed) or not any(typed), "Mixed range schemas for one input")
    if all(typed):
        require(all(all(item[field] == items[0][field] for field in COUNT_FIELDS) for item in items), "Mixed source/count identities")
    end = 0
    for item in sorted(items, key=lambda row: row["first_event"]):
        require(integer(item["first_event"]) and integer(item["event_count"], 1) and item["first_event"] == end, "Gap/overlap in eligible ranges")
        end += item["event_count"]
    require(end == lengths[0], "Incomplete source-eligible coverage")
    return end


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Check source-bound input before cmsRun; never runs analysis or submits jobs")
    parser.add_argument("--metadata", required=True)
    parser.add_argument("--submitted-config", required=True)
    parser.add_argument("--runtime-config", required=True)
    parser.add_argument("--output", required=True)
    arguments = parser.parse_args()
    if os.path.isfile(arguments.output):
        os.remove(arguments.output)
    result = source_preflight(arguments.metadata, arguments.submitted_config, arguments.runtime_config)
    with open(arguments.output, "w") as handle:
        json.dump(result, handle, indent=2, sort_keys=True, allow_nan=False)
        handle.write("\n")
    print("SOURCE_PREFLIGHT=" + result["status"])
