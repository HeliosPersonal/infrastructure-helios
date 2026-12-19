"""Keycloak and RabbitMQ metrics: chart values, Alloy scrapes and the observability doc."""
import os
import re
import unittest

from test_monitoring_coverage_static import _pod, _relabel, _rules, _targets_component
from test_retirement_static import (REPO_ROOT, SCRAPE_RECEIVER, _block, _list_items, _read,
                                    _render_production)

TF_DIR = os.path.join(REPO_ROOT, "terraform")
DOC_PATH = os.path.join(REPO_ROOT, "docs", "OBSERVABILITY.md")

SCRAPES = {
    "keycloak": dict(labels={"app.kubernetes.io/name": "keycloak"}, port="9000",
                     negatives=[("infra-production", {"app.kubernetes.io/name": "postgres"}),
                                ("apps-production", {"app.kubernetes.io/name": "keycloak"})]),
    "rabbitmq": dict(labels={"app.kubernetes.io/name": "rabbitmq"}, port="15692",
                     negatives=[("infra-production", {"app.kubernetes.io/name": "redis"}),
                                ("apps-production", {"app.kubernetes.io/name": "rabbitmq"})]),
}


def _set_entries(tf_file):
    text = _read(os.path.join(TF_DIR, tf_file))
    return dict(re.findall(r'(?m)^\s*name\s*=\s*"([^"]+)"\s*\n\s*value\s*=\s*"([^"]*)"', text))


class ChartValuesTests(unittest.TestCase):

    def test_keycloak_metrics_use_the_top_level_chart_key(self):
        entries = _set_entries("keycloak.tf")
        self.assertEqual(entries.get("metrics.enabled"), "true")

    def test_keycloak_old_noop_key_is_gone(self):
        self.assertNotIn("keycloak.metrics.enabled", _set_entries("keycloak.tf"))
        self.assertNotIn("keycloak.metrics.enabled", _read(os.path.join(TF_DIR, "keycloak.tf")).replace(
            "# keycloak.metrics.enabled", ""), "the old key must not be set")

    def test_rabbitmq_metrics_enabled(self):
        self.assertEqual(_set_entries("rabbitmq.tf").get("metrics.enabled"), "true")

    def test_rabbitmq_memory_alarm_is_absolute_and_below_container_limit(self):
        entries = _set_entries("rabbitmq.tf")
        self.assertEqual(entries.get("config.memoryHighWatermark.enabled"), "true")
        self.assertEqual(entries.get("config.memoryHighWatermark.type"), "absolute")
        self.assertEqual(entries.get("config.memoryHighWatermark.value"), "256MiB")
        self.assertEqual(entries.get("resources.limits.memory"), "512Mi")


class AlloyScrapeTests(unittest.TestCase):

    def setUp(self):
        self.rendered = _render_production()

    def test_scrape_settings(self):
        for job in SCRAPES:
            with self.subTest(job=job):
                block = _block(self.rendered, 'prometheus.scrape "%s"' % job)
                self.assertRegex(block, r'job_name\s*=\s*"%s"' % job)
                self.assertRegex(block, r'metrics_path\s*=\s*"/metrics"')
                self.assertRegex(block, r'scrape_interval\s*=\s*"1m"')
                self.assertEqual(_list_items(block, "forward_to"), [SCRAPE_RECEIVER])

    def test_targets_selected_and_port_forced(self):
        for job, spec in SCRAPES.items():
            with self.subTest(job=job):
                scrape = _block(self.rendered, 'prometheus.scrape "%s"' % job)
                rules = _rules(_targets_component(self.rendered, scrape))
                out = _relabel(rules, _pod("infra-production", labels=spec["labels"], address="10.42.0.7:1234"))
                self.assertIsNotNone(out, "the %s pod is not selected" % job)
                self.assertEqual(out["__address__"], "10.42.0.7:" + spec["port"])
                self.assertEqual(out.get("pod"), "pod-x")
                self.assertEqual(out.get("namespace"), "infra-production")
                for ns, labels in spec["negatives"]:
                    self.assertIsNone(_relabel(rules, _pod(ns, labels=labels)),
                                      "%s must not select %s %s" % (job, ns, labels))


class DocTests(unittest.TestCase):

    def test_doc_lists_both_jobs(self):
        doc = _read(DOC_PATH)
        self.assertRegex(doc, r"Keycloak[^\n]*9000")
        self.assertRegex(doc, r"RabbitMQ[^\n]*15692")
        self.assertRegex(doc, r"`keycloak`")
        self.assertRegex(doc, r"`rabbitmq`")


if __name__ == "__main__":
    unittest.main()
