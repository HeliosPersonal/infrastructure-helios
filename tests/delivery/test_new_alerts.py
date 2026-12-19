import os
import re
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIG_DIR = os.path.join(REPO_ROOT, "terraform", "openobserve-config")
ALERTS_PATH = os.path.join(CONFIG_DIR, "alerts.tf")
README_PATH = os.path.join(CONFIG_DIR, "README.md")
OBSERVABILITY_PATH = os.path.join(REPO_ROOT, "docs", "OBSERVABILITY.md")

NEW_ALERTS = ("openobserve-ingestion-errors", "postgres-down", "alloy-export-failing", "alloy-dropping-data")


def _read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _alert_block(name):
    """Return the text of the openobserve_alert resource with this name, or None."""
    text = _read(ALERTS_PATH)
    starts = [m.start() for m in re.finditer(r'(?m)^resource "openobserve_alert" "[^"]+" \{', text)]
    starts.append(len(text))
    for begin, end in zip(starts, starts[1:]):
        block = text[begin:end]
        if re.search(r'(?m)^\s*name\s*=\s*"%s"\s*$' % re.escape(name), block):
            return block
    return None


class AlertTestCase(unittest.TestCase):
    def block(self, name):
        block = _alert_block(name)
        self.assertIsNotNone(block, "alerts.tf has no alert named %r" % name)
        return block

    def assertCommonShape(self, block):
        self.assertRegex(block, r"destinations\s*=\s*local\.destinations")
        self.assertRegex(block, r"notify_on_recovery\s*=\s*true")
        self.assertRegex(block, r"recovery_destinations\s*=\s*local\.destinations")
        self.assertRegex(block, r'frequency\s*=\s*5\b')
        self.assertRegex(block, r'frequency_type\s*=\s*"minutes"')
        self.assertRegex(block, r"period\s*=\s*5\b")
        description = re.search(r'description\s*=\s*"([^"]+)"', block)
        self.assertIsNotNone(description, "alert needs a description")
        self.assertRegex(description.group(1), r"(?i)check", "description must say what to check")
        self.assertRegex(description.group(1), r"^[\x00-\x7f]+$", "description must be English/ASCII")


class OpenobserveIngestionErrorsTest(AlertTestCase):
    def test_alert_reads_openobserve_ingestion_errors_from_logs(self):
        block = self.block("openobserve-ingestion-errors")
        self.assertCommonShape(block)
        self.assertRegex(block, r'stream_type\s*=\s*"logs"')
        self.assertRegex(block, r'stream_name\s*=\s*"default"')
        self.assertIn("openobserve-standalone", block)
        self.assertRegex(block, r"(?i)ingestion error|MemoryTableOverflowError")
        # OpenObserve logs the alert's own query plan (INFO) with these literals, so the
        # alert would match itself; only lines that start with an ERROR level may count.
        self.assertIn("re_match(message, '^[0-9T:.+-]+ ERROR ')", block)
        self.assertRegex(block, r"(?i)count\s*\(")
        self.assertRegex(block, r"(?i)>\s*0")


class PostgresDownTest(AlertTestCase):
    def test_alert_watches_up_metric_of_postgres_job(self):
        block = self.block("postgres-down")
        self.assertCommonShape(block)
        self.assertRegex(block, r'stream_type\s*=\s*"metrics"')
        self.assertRegex(block, r'stream_name\s*=\s*"up"')
        self.assertRegex(block, r'column\s*=\s*"job"')
        self.assertRegex(block, r'value\s*=\s*"postgres"')
        self.assertRegex(block, r'function\s*=\s*"min"')
        self.assertRegex(block, r'column\s*=\s*"value"')
        self.assertRegex(block, r'operator\s*=\s*"<"\s*\n\s*value\s*=\s*"1"')


class AlloyExportFailingTest(AlertTestCase):
    def test_alert_counts_alloy_export_failures(self):
        block = self.block("alloy-export-failing")
        self.assertCommonShape(block)
        self.assertRegex(block, r'stream_type\s*=\s*"logs"')
        self.assertRegex(block, r'stream_name\s*=\s*"default"')
        self.assertRegex(block, r"app\s*=\s*'alloy'|app\s*=\s*alloy|\"alloy\"")
        self.assertIn("Exporting failed. Dropping data", block)
        self.assertIn("final error sending batch", block)
        self.assertRegex(block, r"(?i)count\s*\(")
        self.assertRegex(block, r">\s*5\b")


class AlloyDroppingDataTest(AlertTestCase):
    def test_alert_reads_the_dropped_entries_counter(self):
        block = self.block("alloy-dropping-data")
        self.assertRegex(block, r'stream_type\s*=\s*"metrics"')
        self.assertRegex(block, r'stream_name\s*=\s*"loki_write_dropped_entries_total"')
        self.assertRegex(block, r"(?i)max\(value\)\s*-\s*min\(value\)")
        self.assertRegex(block, r"(?i)group by reason")
        self.assertRegex(block, r"destinations\s*=\s*local\.destinations")
        self.assertRegex(block, r"notify_on_recovery\s*=\s*true")
        description = re.search(r'description\s*=\s*"([^"]+)"', block).group(1)
        self.assertRegex(description, r"(?i)check")
        self.assertRegex(description, r"^[\x00-\x7f]+$")


class DocumentationTest(unittest.TestCase):
    def test_readme_lists_the_new_alerts_and_counts_ten(self):
        readme = _read(README_PATH)
        for name in NEW_ALERTS:
            self.assertIn(name, readme)
        self.assertNotIn("nine production alerts", readme)
        self.assertIn("ten production alerts", readme)

    def test_observability_doc_counts_ten_alerts(self):
        doc = _read(OBSERVABILITY_PATH)
        self.assertNotIn("the nine alerts", doc)
        self.assertIn("the ten alerts", doc)


if __name__ == "__main__":
    unittest.main()
