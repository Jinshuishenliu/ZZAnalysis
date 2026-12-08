from __future__ import print_function

import ast
import os
import shutil
import subprocess
import tempfile
import time
import unittest


TEST = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(TEST, "../scripts/batch_Condor.py")) as handle:
    factory = ast.parse(handle.read())
module = ast.parse("")
module.body = [node for node in factory.body if isinstance(node, ast.FunctionDef) and node.name == "_batchScriptBase"]
namespace = {}
eval(compile(module, "batch_Condor.py", "exec"), namespace)
WORKER = namespace["_batchScriptBase"](prefetchInputs=True)
FUNCTIONS = "setup_proxy() {" + WORKER.split("setup_proxy() {", 1)[1].split("is_retryable_run_failure()", 1)[0]
TRAP = WORKER[WORKER.index("ZZ_BOOTSTRAP_COMPLETE=0"):WORKER.index("\nuname -srm")]


class PrefetchRegression(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="hig25003_prefetch_")
        for name in ("bin", "home", "scratch"):
            os.makedirs(os.path.join(self.directory, name))
        self.environment = os.environ.copy()
        self.environment.update(PATH=os.path.join(self.directory, "bin") + ":" + os.environ["PATH"],
                                HOME=os.path.join(self.directory, "home"),
                                X509_USER_PROXY=os.path.join(self.directory, "missing"),
                                _CONDOR_SCRATCH_DIR=os.path.join(self.directory, "scratch"),
                                ZZ_XRD_REDIRECTORS="root://first/ root://second/", ZZ_PREFETCH_MAX_ATTEMPTS="1",
                                ZZ_PREFETCH_RETRY_DELAY="0", ZZ_PREFETCH_TOTAL_TIMEOUT="5",
                                ZZ_XRD_ATTEMPT_TIMEOUT="2")
        self.write("bin/voms-proxy-info", "#!/bin/bash\nread proxy_seconds cms_seconds vo < \"$2\"\n"
                   "case \"$3\" in -timeleft) echo \"$proxy_seconds\";; -actimeleft) echo \"$cms_seconds\";; -fqan) echo \"/$vo/Role=NULL/Capability=NULL\";; esac\n", True)
        self.write("bin/xrdcp", "#!/bin/bash\necho called >> calls.txt\nexit 53\n", True)
        self.write("run_cfg.py", "fileNames = cms.untracked.vstring('/store/input.root'),\n")

    def tearDown(self):
        shutil.rmtree(self.directory)

    def write(self, name, content, executable=False):
        path = os.path.join(self.directory, name)
        with open(path, "w") as handle:
            handle.write(content)
        if executable:
            os.chmod(path, 0o755)
        return path

    def proxy(self, name, proxy_seconds=7200, cms_seconds=7200, vo="cms"):
        return self.write(name, "%d %d %s\n" % (proxy_seconds, cms_seconds, vo))

    def run_shell(self, command, trap=False):
        prefix = "set -eu\nZZ_PREFETCH_MAX_ATTEMPTS=${ZZ_PREFETCH_MAX_ATTEMPTS:-1}\n"
        if trap:
            prefix += "TRANSFER_DIR=\"$PWD/staged\"\nSUBMIT_DIR=\"$PWD/jobs/sample\"\n" + TRAP + "\n"
        process = subprocess.Popen(["bash", "-c", prefix + FUNCTIONS + "\n" + command], cwd=self.directory,
                                   env=self.environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        output = process.communicate()[0].decode("utf-8")
        return process.returncode, output

    def test_delegated_proxy_precedes_home(self):
        scratch = self.proxy("scratch/x509up_delegated")
        self.proxy("home/x509up_u%d" % os.getuid())
        status, output = self.run_shell("setup_proxy; echo SELECTED=$X509_USER_PROXY")
        self.assertEqual(status, 0, output)
        self.assertIn("SELECTED=" + scratch, output)

    def test_expired_environment_falls_back_to_valid_delegated_proxy(self):
        self.environment["X509_USER_PROXY"] = self.proxy("expired", 0, 0)
        scratch = self.proxy("scratch/x509up_delegated")
        status, output = self.run_shell("setup_proxy; echo SELECTED=$X509_USER_PROXY")
        self.assertEqual(status, 0, output)
        self.assertIn("SELECTED=" + scratch, output)

    def test_valid_environment_precedes_scratch(self):
        selected = self.proxy("explicit")
        self.environment["X509_USER_PROXY"] = selected
        self.proxy("scratch/x509up_delegated")
        status, output = self.run_shell("setup_proxy; echo SELECTED=$X509_USER_PROXY")
        self.assertEqual(status, 0, output)
        self.assertIn("SELECTED=" + selected, output)

    def test_shared_home_fallback(self):
        selected = self.proxy("home/x509up_u%d" % os.getuid())
        status, output = self.run_shell("setup_proxy; echo SELECTED=$X509_USER_PROXY")
        self.assertEqual(status, 0, output)
        self.assertIn("SELECTED=" + selected, output)

    def test_expired_short_voms_or_non_cms_fail_before_network(self):
        for proxy_seconds, cms_seconds, vo in ((0, 7200, "cms"), (7200, 0, "cms"),
                                               (7200, 3599, "cms"), (7200, 7200, "atlas")):
            self.environment["X509_USER_PROXY"] = self.proxy("invalid", proxy_seconds, cms_seconds, vo)
            status, output = self.run_shell("prefetch_inputs")
            self.assertEqual(status, 108, output)
            self.assertFalse(os.path.exists(os.path.join(self.directory, "calls.txt")))

    def test_success_after_failed_endpoint_survives_errexit(self):
        self.environment["X509_USER_PROXY"] = self.proxy("valid")
        self.write("bin/xrdcp", "#!/bin/bash\nif [ \"$1\" = --version ]; then echo fake-xrdcp; exit 0; fi\n"
                   "echo \"$*\" >> calls.txt\ncase \"$*\" in *root://first/*) exit 53;; esac\n"
                   "printf payload > \"${@: -1}\"\n", True)
        status, output = self.run_shell("prefetch_inputs")
        self.assertEqual(status, 0, output)
        self.assertTrue(os.path.exists(os.path.join(self.directory, "input_files/prefetch.done")))
        with open(os.path.join(self.directory, "run_cfg.py")) as handle:
            self.assertIn("file:" + self.directory + "/input_files/input.root", handle.read())
        with open(os.path.join(self.directory, "calls.txt")) as handle:
            calls = handle.read()
        self.assertEqual(calls.count("--retry 0"), 2)
        self.assertEqual(calls.count("--cksum adler32:print"), 2)

    def test_hanging_client_has_a_total_walltime_bound(self):
        self.environment.update(X509_USER_PROXY=self.proxy("valid"), ZZ_PREFETCH_TOTAL_TIMEOUT="2",
                                ZZ_XRD_ATTEMPT_TIMEOUT="1", ZZ_PREFETCH_MAX_ATTEMPTS="3")
        self.write("bin/xrdcp", "#!/bin/bash\nif [ \"$1\" = --version ]; then echo fake; exit 0; fi\nsleep 20\n", True)
        started = time.time()
        status, output = self.run_shell("prefetch_inputs")
        self.assertEqual(status, 101, output)
        self.assertLess(time.time() - started, 7.)
        self.assertFalse(os.path.exists(os.path.join(self.directory, "input_files/prefetch.done")))

    def test_parser_failure_does_not_start_a_download(self):
        self.environment["X509_USER_PROXY"] = self.proxy("valid")
        self.write("bin/xrdcp", "#!/bin/bash\nif [ \"$1\" = --version ]; then echo fake; exit 0; fi\ntouch calls.txt\n", True)
        self.write("run_cfg.py", "no_inputs = True\n")
        status, output = self.run_shell("prefetch_inputs")
        self.assertEqual(status, 102, output)
        self.assertFalse(os.path.exists(os.path.join(self.directory, "calls.txt")))

    def test_bootstrap_failure_preserves_diagnostics_without_root(self):
        status, output = self.run_shell("prefetch_inputs", trap=True)
        self.assertEqual(status, 108, output)
        with open(os.path.join(self.directory, "staged/jobs/sample/exitStatus.txt")) as handle:
            self.assertEqual(handle.read(), "108")
        self.assertTrue(os.path.isfile(os.path.join(self.directory, "staged/jobs/sample/prefetch.log")))
        self.assertFalse(os.path.exists(os.path.join(self.directory, "staged/jobs/sample/ZZ4lAnalysis.root")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
