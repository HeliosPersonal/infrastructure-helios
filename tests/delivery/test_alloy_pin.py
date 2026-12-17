import json
import os
import re
import subprocess
import unittest

from docker_gate import require_helm

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(TESTS_DIR))
TF_PATH = os.path.join(REPO_ROOT, "terraform", "monitoring.tf")
PINS_PATH = os.path.join(TESTS_DIR, "pins.json")
CHART_NAME = "alloy"
CHART_REPO = "https://grafana.github.io/helm-charts"
HELM_TIMEOUT_SECONDS = 120


class AlloyPinTests(unittest.TestCase):

    def _chart_version_from_terraform(self):
        with open(TF_PATH, encoding="utf-8") as fh:
            tf = fh.read()
        block = re.search(r'resource\s+"helm_release"\s+"grafana_alloy"\s*\{(.*?)\n\}', tf, re.S)
        self.assertIsNotNone(block, "helm_release grafana_alloy not found in monitoring.tf")
        version = re.search(r'^\s*version\s*=\s*"([^"]+)"', block.group(1), re.M)
        self.assertIsNotNone(version, "grafana_alloy has no pinned chart version")
        return version.group(1)

    def _unreachable(self, reason):
        if os.environ.get("DELIVERY_REQUIRE_HELM") == "1":
            self.fail("helm-unavailable: %s" % reason)
        self.skipTest("SKIP helm-unavailable: %s" % reason)

    def test_alloy_image_matches_chart_app_version(self):
        chart_version = self._chart_version_from_terraform()
        with open(PINS_PATH, encoding="utf-8") as fh:
            pinned = json.load(fh)["alloy"]
        self.assertEqual(pinned["chart"], chart_version,
                         "pins.json alloy.chart must equal the version in monitoring.tf")
        self.assertTrue(pinned["image"].startswith("grafana/alloy:"),
                        "pins.json alloy.image must be a grafana/alloy tag")
        image_tag = pinned["image"].split(":", 1)[1]

        require_helm(self)
        try:
            proc = subprocess.run(
                ["helm", "show", "chart", CHART_NAME, "--repo", CHART_REPO,
                 "--version", chart_version],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=HELM_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            self._unreachable("`helm show chart` did not finish within %d s" % HELM_TIMEOUT_SECONDS)
        if proc.returncode != 0:
            detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
            self._unreachable("`helm show chart` exited %d: %s"
                              % (proc.returncode, detail[-1] if detail else "no output"))

        chart_text = proc.stdout.decode("utf-8", "replace")
        app = re.search(r'^appVersion:\s*"?([^"\s]+)"?\s*$', chart_text, re.M)
        self.assertIsNotNone(app, "chart %s %s has no appVersion" % (CHART_NAME, chart_version))
        self.assertEqual(app.group(1), image_tag,
                         "pinned Alloy image tag must equal the chart appVersion")


if __name__ == "__main__":
    unittest.main()
