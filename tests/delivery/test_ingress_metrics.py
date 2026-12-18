import os
import re
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
INGRESS_TF = os.path.join(REPO_ROOT, "terraform", "ingress.tf")


def _ingress_nginx_release():
    with open(INGRESS_TF) as fh:
        text = fh.read()
    start = text.index('resource "helm_release" "ingress_nginx"')
    end = text.index("\nresource ", start + 1)
    return text[start:end]


class IngressMetricsTest(unittest.TestCase):
    def test_controller_metrics_are_enabled(self):
        # Without this chart value the controller starts without --enable-metrics
        # and :10254/metrics serves only Go and process series, so the Alloy
        # nginx-ingress scrape never sees nginx_ingress_controller_*.
        release = _ingress_nginx_release()
        pattern = re.compile(
            r'\{\s*name\s*=\s*"controller\.metrics\.enabled"\s*value\s*=\s*"true"\s*\}')
        self.assertRegex(release, pattern)

    def test_no_servicemonitor_is_requested(self):
        # Alloy scrapes the pod directly; the Prometheus Operator CRDs are not installed.
        release = _ingress_nginx_release()
        self.assertNotIn("serviceMonitor", release)


if __name__ == "__main__":
    unittest.main()
