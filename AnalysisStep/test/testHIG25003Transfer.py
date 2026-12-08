from __future__ import print_function

import ast
import imp
import os
import shutil
import subprocess
import tempfile
import unittest


TEST = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(TEST, "../scripts/batch_Condor.py")) as handle:
    module = ast.parse(handle.read())
module.body = [node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == "_batchScriptBase"]
namespace = {}
eval(compile(module, "batch_Condor.py", "exec"), namespace)
WORKER = namespace["_batchScriptBase"]()
START = WORKER.index('if [ -n "$TRANSFER_DIR" ] ; then')
TRANSFER = WORKER[START:WORKER.index("\nexit $jobStatus", START)] + "\nexit $jobStatus\n"
PUBLISH = ("publish_exit_status() {" + WORKER.split("publish_exit_status() {", 1)[1].split("record_bootstrap_failure() {", 1)[0]
           if "publish_exit_status() {" in WORKER else "")
TRAP = WORKER[WORKER.index("ZZ_BOOTSTRAP_COMPLETE=0"):WORKER.index("\nuname -srm")]


class TransferRegression(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="hig25003_transfer_")
        self.addCleanup(shutil.rmtree, self.directory)
        for name in ("scratch", "bin"):
            os.makedirs(os.path.join(self.directory, name))
        self.scratch = os.path.join(self.directory, "scratch")
        self.stage = os.path.join(self.directory, "stage/jobs/sample_Chunk0")
        self.environment = os.environ.copy()
        self.environment.update(PATH=os.path.join(self.directory, "bin") + ":/usr/bin:/bin",
                                SUBMIT_DIR=os.path.join(self.directory, "jobs/sample_Chunk0"),
                                TRANSFER_DIR=os.path.join(self.directory, "stage"),
                                _CONDOR_SCRATCH_DIR=self.scratch, STAGE=self.stage,
                                CALLS=os.path.join(self.directory, "calls.txt"))
        self.write("scratch/ZZ4lAnalysis.root", "root payload\n")
        self.write("scratch/diagnostic_probe.txt", "diagnostic\n")
        self.write("scratch/prefetch.log", "prefetch\n")
        self.write("bin/cp", """#!/bin/bash
printf 'cp %s\\n' "$*" >> "$CALLS"
source_name=$(basename "${2:-}")
destination="${@: -1}"
destination="${destination%/}"
if [ "$MODE" = root_copy_failure ] && [ "$source_name" = ZZ4lAnalysis.root ]; then exit 23; fi
if [ "$source_name" = exitStatus.txt ] && [ "$destination" != "$STAGE" ]; then
    if [ -e "$destination" ]; then echo 'INJECTED: cannot overwrite closed status file' >&2; exit 23; fi
    if [ "$MODE" = status_copy_failure ]; then exit 23; fi
    if [ "$MODE" = status_partial_failure ]; then printf 0 > "$destination"; exit 23; fi
fi
copy_status=0
/usr/bin/cp "$@" || copy_status=$?
if [ "$destination" = "$STAGE" ]; then
    if [ "$MODE" = diagnostic_copy_failure ]; then
        rm -f "$destination/diagnostic_probe.txt"
        copy_status=23
    fi
    if [ -f "$STAGE/exitStatus.txt" ]; then chmod 444 "$STAGE/exitStatus.txt"; fi
elif [ "$source_name" = exitStatus.txt ] && [ -e "$destination" ]; then
    chmod 444 "$destination"
fi
exit "$copy_status"
""", True)
        self.write("bin/mv", """#!/bin/bash
printf 'mv %s\\n' "$*" >> "$CALLS"
case "$*" in
    *exitStatus.txt.partial*) if [ "$MODE" = status_rename_failure ]; then exit 23; fi ;;
    *ZZ4lAnalysis.root.partial*) if [ "$MODE" = root_rename_failure ]; then exit 23; fi ;;
esac
/usr/bin/mv "$@"
""", True)
        self.write("bin/mkdir", "#!/bin/bash\nif [ \"$MODE\" = mkdir_failure ]; then exit 23; fi\n/usr/bin/mkdir \"$@\"\n", True)
        self.write("bin/rm", "#!/bin/bash\nif [ \"$MODE\" = cleanup_failure ]; then exit 23; fi\n/usr/bin/rm \"$@\"\n", True)

    def write(self, name, content, executable=False):
        path = os.path.join(self.directory, name)
        with open(path, "w") as handle:
            handle.write(content)
        if executable:
            os.chmod(path, 0o755)
        return path

    def run_transfer(self, mode="normal", initial=0, remote=True, local_status=True):
        if local_status:
            self.write("scratch/exitStatus.txt", str(initial))
        environment = dict(self.environment, MODE=mode, jobStatus=str(initial))
        if not remote:
            environment["TRANSFER_DIR"] = ""
        script = "set +euo pipefail\n" + PUBLISH + "\n" + TRANSFER
        process = subprocess.Popen(["bash", "-c", script], cwd=self.scratch, env=environment,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        output = process.communicate()[0].decode("utf-8", "replace")
        path = os.path.join(self.stage, "exitStatus.txt")
        marker = None
        if os.path.isfile(path):
            with open(path) as handle:
                marker = handle.read()
        return process.returncode, marker, output

    def test_success_publishes_once_on_write_once_storage(self):
        status, marker, output = self.run_transfer()
        self.assertEqual((status, marker), (0, "0"), output)
        self.assertNotIn("Permission denied", output)
        with open(self.environment["CALLS"]) as handle:
            calls = handle.read().splitlines()
        status_copies = [line for line in calls if line.startswith("cp ") and "exitStatus.txt" in line]
        self.assertEqual(len(status_copies), 1, calls)
        self.assertTrue(calls[-1].startswith("mv ") and "exitStatus.txt.partial" in calls[-1], calls)
        self.assertFalse(os.path.exists(os.path.join(self.stage, "exitStatus.txt.partial")))

    def test_diagnostic_failure_publishes_106_not_old_zero(self):
        status, marker, output = self.run_transfer("diagnostic_copy_failure")
        self.assertEqual((status, marker), (106, "106"), output)
        self.assertTrue(os.path.isfile(os.path.join(self.stage, "ZZ4lAnalysis.root")))

    def test_root_copy_failure_publishes_106(self):
        status, marker, output = self.run_transfer("root_copy_failure")
        self.assertEqual((status, marker), (106, "106"), output)
        self.assertFalse(os.path.exists(os.path.join(self.stage, "ZZ4lAnalysis.root")))

    def test_root_rename_failure_publishes_106(self):
        status, marker, output = self.run_transfer("root_rename_failure")
        self.assertEqual((status, marker), (106, "106"), output)

    def test_analysis_failure_keeps_nonzero_and_skips_root(self):
        status, marker, output = self.run_transfer(initial=7)
        self.assertEqual((status, marker), (7, "7"), output)
        self.assertFalse(os.path.exists(os.path.join(self.stage, "ZZ4lAnalysis.root")))

    def test_status_copy_failure_never_publishes_zero(self):
        status, marker, output = self.run_transfer("status_copy_failure")
        self.assertEqual((status, marker), (106, None), output)

    def test_status_partial_copy_is_not_a_success_marker(self):
        status, marker, output = self.run_transfer("status_partial_failure")
        self.assertEqual((status, marker), (106, None), output)

    def test_status_rename_failure_never_publishes_zero(self):
        status, marker, output = self.run_transfer("status_rename_failure")
        self.assertEqual((status, marker), (106, None), output)

    def test_directory_failure_stops_before_copy(self):
        status, marker, output = self.run_transfer("mkdir_failure")
        self.assertEqual((status, marker), (106, None), output)
        self.assertFalse(os.path.exists(self.environment["CALLS"]))

    def test_cleanup_failure_stops_before_copy(self):
        status, marker, output = self.run_transfer("cleanup_failure")
        self.assertEqual((status, marker), (106, None), output)
        self.assertFalse(os.path.exists(self.environment["CALLS"]))

    def test_old_closed_marker_and_partial_are_removed(self):
        os.makedirs(self.stage)
        for name in ("exitStatus.txt", "exitStatus.txt.partial"):
            path = self.write("stage/jobs/sample_Chunk0/" + name, "0")
            os.chmod(path, 0o444)
        status, marker, output = self.run_transfer("diagnostic_copy_failure")
        self.assertEqual((status, marker), (106, "106"), output)

    def test_local_marker_write_failure_does_not_publish_stale_zero(self):
        path = self.write("scratch/exitStatus.txt", "0")
        os.chmod(path, 0o444)
        status, marker, output = self.run_transfer(local_status=False)
        self.assertEqual((status, marker), (106, None), output)

    def test_no_remote_preserves_analysis_status(self):
        status, marker, output = self.run_transfer(initial=7, remote=False)
        self.assertEqual((status, marker), (7, None), output)
        self.assertFalse(os.path.exists(self.environment["CALLS"]))

    def test_only_root_and_status_do_not_require_optional_diagnostics(self):
        os.remove(os.path.join(self.scratch, "diagnostic_probe.txt"))
        os.remove(os.path.join(self.scratch, "prefetch.log"))
        status, marker, output = self.run_transfer()
        self.assertEqual((status, marker), (0, "0"), output)

    def test_bootstrap_failure_uses_the_same_write_once_publisher(self):
        environment = dict(self.environment, MODE="normal")
        process = subprocess.Popen(["bash", "-c", "set -eu\n" + TRAP + "\nexit 7\n"],
                                   cwd=self.scratch, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        output = process.communicate()[0].decode("utf-8", "replace")
        self.assertEqual(process.returncode, 7, output)
        with open(os.path.join(self.stage, "exitStatus.txt")) as handle:
            self.assertEqual(handle.read(), "7")
        self.assertFalse(os.path.exists(os.path.join(self.stage, "exitStatus.txt.partial")))

    def test_bootstrap_publication_failure_never_turns_into_success(self):
        environment = dict(self.environment, MODE="status_rename_failure")
        process = subprocess.Popen(["bash", "-c", "set -eu\n" + TRAP + "\nexit 7\n"],
                                   cwd=self.scratch, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        output = process.communicate()[0].decode("utf-8", "replace")
        self.assertEqual(process.returncode, 7, output)
        self.assertIn("cannot publish", output)
        self.assertFalse(os.path.exists(os.path.join(self.stage, "exitStatus.txt")))

    def test_real_monitor_distinguishes_diagnostic_failure(self):
        try:
            import ROOT
            import FWCore.ParameterSet.Config
        except ImportError:
            self.skipTest("Requires CMSSW ROOT fixtures")
        fixtures = imp.load_source("transfer_root_fixtures", os.path.join(TEST, "hig25003_test_fixtures.py"))
        monitor = imp.load_source("transfer_monitor", os.path.join(TEST, "../scripts/check_hig25003_production.py"))
        factory = fixtures.OutputFixture()
        factory.directory = self.scratch
        root_path = factory.root_fixture()
        metadata = factory.metadata()
        factory.write_json("job_provenance.json", metadata)
        factory.write_json("output_validation.json", dict(status="COMPLETE", provenance=metadata,
                           sha256=fixtures.validation.file_hash(root_path)))
        status, marker, output = self.run_transfer()
        self.assertEqual((status, marker), (0, "0"), output)
        self.assertEqual(monitor.classify(self.stage, metadata), "complete")
        status, marker, output = self.run_transfer("diagnostic_copy_failure")
        self.assertEqual((status, marker), (106, "106"), output)
        self.assertEqual(monitor.classify(self.stage, metadata), "failed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
