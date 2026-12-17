"""Validates the rendered test config with the pinned Alloy image.

Uses `validate` from grafana/alloy:v1.22.0 (the pinned image has the subcommand).
"""
import os
import secrets
import shutil
import subprocess
import tempfile
import unittest
import uuid

from docker_gate import require_docker
import tftpl

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(TESTS_DIR))
HARNESS_PATH = os.path.join(TESTS_DIR, "fixtures", "alloy-harness.alloy.tftpl")
FANOUT_PATH = os.path.join(REPO_ROOT, "terraform", "values", "alloy-fanout.alloy.tftpl")
IMAGE = "grafana/alloy:v1.22.0"
VALIDATE_TIMEOUT_SECONDS = 120


def render_test_config():
    harness = tftpl.render(HARNESS_PATH, {
        "incumbent_url": "http://host.docker.internal:9",
        "otlp_encoding": "json",
    })
    fanout = tftpl.render(FANOUT_PATH, {
        "openobserve_url": "http://host.docker.internal:10",
        "openobserve_org": "default",
        "candidate_scope_regex": "^(platform)$",
        "retry_max_elapsed": "10s",
        "queue_size": "1000",
        "otlp_encoding": "json",
    })
    return harness + "\n" + fanout


class AlloyFanoutValidateTests(unittest.TestCase):

    def test_rendered_config_validates(self):
        require_docker(self)
        tmpdir = tempfile.mkdtemp(prefix="alloy-validate-")
        self.addCleanup(shutil.rmtree, tmpdir, True)
        with open(os.path.join(tmpdir, "config.alloy"), "w", encoding="utf-8") as fh:
            fh.write(render_test_config())
        # Same environment as the runtime container, with a throwaway value generated per run.
        sentinel = secrets.token_urlsafe(24)
        name = "alloy-validate-" + uuid.uuid4().hex[:8]
        argv = ["docker", "run", "--rm", "--name", name,
                "-e", "OPENOBSERVE_USER=fixture",
                "-e", "OPENOBSERVE_PASSWORD=" + sentinel,
                "-v", "%s:/etc/alloy-test:ro" % tmpdir,
                IMAGE, "validate", "/etc/alloy-test/config.alloy"]
        try:
            proc = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  timeout=VALIDATE_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
            self.fail("alloy validate did not finish within %d s" % VALIDATE_TIMEOUT_SECONDS)
        output = proc.stdout.decode("utf-8", "replace").replace(sentinel, "<redacted>")
        self.assertEqual(proc.returncode, 0,
                         "alloy validate exited %d:\n%s" % (proc.returncode, output[-4000:]))


if __name__ == "__main__":
    unittest.main()
