from __future__ import print_function

import ast
import os
import shutil
import subprocess
import tempfile
import unittest


TEST = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(TEST, "../scripts/batch_Condor.py")) as handle:
    factory = ast.parse(handle.read())
module = ast.parse("")
module.body = [node for node in factory.body if isinstance(node, ast.FunctionDef) and node.name == "_batchScriptBase"]
namespace = {}
eval(compile(module, "batch_Condor.py", "exec"), namespace)
WORKER = namespace["_batchScriptBase"](prefetchInputs=True)
TRAP = WORKER[WORKER.index("ZZ_BOOTSTRAP_COMPLETE=0"):WORKER.index("\nuname -srm")]


class RuntimeBootstrapRegression(unittest.TestCase):
    def setUp(self):
        self.assertIn("setup_cmssw_runtime() {", WORKER)
        self.function = "setup_cmssw_runtime() {" + WORKER.split("setup_cmssw_runtime() {", 1)[1].split("setup_proxy() {", 1)[0]
        self.directory = tempfile.mkdtemp(prefix="hig25003_bootstrap_")
        self.addCleanup(shutil.rmtree, self.directory)
        self.project = os.path.join(self.directory, "CMSSW_TEST")
        self.job = os.path.join(self.project, *(["nested"] * 12 + ["Sample_Chunk1"]))
        self.scratch = os.path.join(self.directory, "scratch")
        self.binary = os.path.join(self.directory, "bin")
        for directory in (self.job, self.scratch, self.binary, os.path.join(self.project, "config"),
                          os.path.join(self.project, ".SCRAM/test_arch")):
            os.makedirs(directory)
        self.write("CMSSW_TEST/.SCRAM/Environment", "SCRAM_PROJECTNAME=CMSSW\n")
        self.write("CMSSW_TEST/.SCRAM/test_arch/Environment", "RELEASETOP=/test/release\n")
        self.version = self.write("CMSSW_TEST/config/scram_version", "V2_TEST\n")
        self.write("bin/cmsRun", "#!/bin/bash\nexit 0\n", True)
        self.write("bin/scram", """#!/bin/bash
printf '%s|%s|%s\\n' "$PWD" "${SCRAM_VERSION:-}" "$*" >> "$CALLS"
if [ "$PWD" != "$EXPECTED_PROJECT" ] || [ "${SCRAM_VERSION:-}" != "V2_TEST" ]; then exit 67; fi
case "${RUNTIME_MODE:-valid}" in
failed) echo SCRAM_FAILURE_SENTINEL >&2; echo 'touch "$BAD_EVAL"'; exit 23 ;;
empty) exit 0 ;;
wrong_project) printf 'export CMSSW_BASE=/wrong/project\\nexport SCRAM_ARCH=test_arch\\n'; exit 0 ;;
wrong_arch) printf 'export CMSSW_BASE=%q\\nexport SCRAM_ARCH=wrong_arch\\n' "$EXPECTED_PROJECT"; exit 0 ;;
eval_failed) echo false; exit 0 ;;
esac
printf 'export CMSSW_BASE=%q\\nexport SCRAM_ARCH=test_arch\\n' "$EXPECTED_PROJECT"
""", True)
        self.environment = os.environ.copy()
        self.environment.update(PATH=self.binary + ":/usr/bin:/bin", SCRAM_ARCH="test_arch", SCRAM_VERSION="V3_INHERITED",
                                SUBMIT_DIR=self.job, _CONDOR_SCRATCH_DIR=self.scratch,
                                EXPECTED_PROJECT=self.project, CALLS=os.path.join(self.directory, "calls.txt"),
                                BAD_EVAL=os.path.join(self.directory, "bad_eval"))
        self.environment.pop("CMSSW_BASE", None)

    def write(self, name, content, executable=False):
        path = os.path.join(self.directory, name)
        with open(path, "w") as handle:
            handle.write(content)
        if executable:
            os.chmod(path, 0o755)
        return path

    def run_bootstrap(self, mode="valid", trap=False):
        environment = dict(self.environment, RUNTIME_MODE=mode)
        script = "set -euo pipefail\n"
        if trap:
            script += 'TRANSFER_DIR="%s/staged"\n' % self.directory + TRAP + "\n"
        script += self.function + '\nsetup_cmssw_runtime || exit 110\nprintf "READY=%s CWD=%s\\n" "$CMSSW_BASE" "$PWD"\n'
        process = subprocess.Popen(["bash", "-c", script], cwd=self.scratch, env=environment,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        output = process.communicate()[0].decode("utf-8")
        return process.returncode, output

    def test_deep_directory_uses_project_pinned_scram(self):
        status, output = self.run_bootstrap()
        self.assertEqual(status, 0, output)
        with open(self.environment["CALLS"]) as handle:
            self.assertEqual(handle.read().strip(), self.project + "|V2_TEST|runtime -sh")

    def test_inherited_scram_three_does_not_override_project(self):
        status, output = self.run_bootstrap()
        self.assertEqual(status, 0, output)
        self.assertIn("SCRAM=V2_TEST", output)

    def test_symlinked_submit_directory_resolves_project(self):
        alias = os.path.join(self.directory, "alias")
        os.symlink(self.project, alias)
        self.environment["SUBMIT_DIR"] = os.path.join(alias, os.path.relpath(self.job, self.project))
        status, output = self.run_bootstrap()
        self.assertEqual(status, 0, output)
        self.assertIn("READY=" + self.project, output)

    def test_runtime_does_not_change_scratch_working_directory(self):
        status, output = self.run_bootstrap()
        self.assertEqual(status, 0, output)
        self.assertIn("CWD=" + self.scratch, output)
        self.assertFalse(os.path.exists(os.path.join(self.project, "prefetch.log")))

    def test_nonzero_scram_does_not_evaluate_partial_output(self):
        status, output = self.run_bootstrap("failed")
        self.assertEqual(status, 110, output)
        self.assertIn("SCRAM_FAILURE_SENTINEL", output)
        self.assertFalse(os.path.exists(self.environment["BAD_EVAL"]))

    def test_empty_runtime_is_not_masked_by_inherited_base(self):
        self.environment["CMSSW_BASE"] = self.project
        status, output = self.run_bootstrap("empty")
        self.assertEqual(status, 110, output)

    def test_wrong_project_is_rejected(self):
        status, output = self.run_bootstrap("wrong_project")
        self.assertEqual(status, 110, output)

    def test_wrong_architecture_is_rejected(self):
        status, output = self.run_bootstrap("wrong_arch")
        self.assertEqual(status, 110, output)

    def test_missing_cmsrun_is_rejected(self):
        os.remove(os.path.join(self.binary, "cmsRun"))
        status, output = self.run_bootstrap()
        self.assertEqual(status, 110, output)

    def test_missing_project_version_is_rejected_before_scram(self):
        os.remove(self.version)
        status, output = self.run_bootstrap()
        self.assertEqual(status, 110, output)
        self.assertFalse(os.path.exists(self.environment["CALLS"]))

    def test_eval_failure_is_rejected(self):
        status, output = self.run_bootstrap("eval_failed")
        self.assertEqual(status, 110, output)

    def test_bootstrap_failure_stages_diagnostics_without_root(self):
        status, output = self.run_bootstrap("failed", trap=True)
        self.assertEqual(status, 110, output)
        staged = os.path.join(self.directory, "staged", os.path.basename(os.path.dirname(self.job)), os.path.basename(self.job))
        with open(os.path.join(staged, "exitStatus.txt")) as handle:
            self.assertEqual(handle.read(), "110")
        with open(os.path.join(staged, "prefetch.log")) as handle:
            self.assertIn("SCRAM_FAILURE_SENTINEL", handle.read())
        self.assertFalse(os.path.exists(os.path.join(staged, "ZZ4lAnalysis.root")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
