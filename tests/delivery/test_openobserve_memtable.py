import os
import re
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(TESTS_DIR))
VALUES = os.path.join(REPO_ROOT, "terraform", "values", "openobserve-values.yaml")
DOC = os.path.join(REPO_ROOT, "docs", "OBSERVABILITY.md")


def _read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _block(text, name):
    """Return the indented lines under a top-level key."""
    match = re.search(r"^%s:[^\n]*\n((?:[ \t]+[^\n]*\n|\n)*)" % re.escape(name), text, re.M)
    assert match, "top-level key %s not found" % name
    return match.group(1)


def _config():
    out = {}
    for line in _block(_read(VALUES), "config").splitlines():
        m = re.match(r'\s+(\w+):\s*"([^"]*)"\s*$', line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def _resource(kind, key):
    line = [l for l in _block(_read(VALUES), "resources").splitlines() if l.strip().startswith(kind + ":")]
    assert line, "resources.%s not found" % kind
    m = re.search(r"\b%s:\s*([0-9]+[A-Za-z]*)" % key, line[0])
    assert m, "resources.%s.%s not found" % (kind, key)
    return m.group(1)


def _mib(quantity):
    m = re.fullmatch(r"(\d+)(Mi|Gi)", quantity)
    assert m, "unsupported quantity %s" % quantity
    return int(m.group(1)) * (1024 if m.group(2) == "Gi" else 1)


class OpenObserveMemtableTests(unittest.TestCase):

    def test_memory_limit_is_4gi(self):
        self.assertEqual(_resource("limits", "memory"), "4Gi")

    def test_memory_request_is_1536mi(self):
        self.assertEqual(_resource("requests", "memory"), "1536Mi")

    def test_cpu_unchanged(self):
        self.assertEqual(_resource("requests", "cpu"), "250m")
        self.assertEqual(_resource("limits", "cpu"), "1000m")

    def test_single_memtable_cap(self):
        self.assertEqual(_config().get("ZO_MAX_FILE_SIZE_IN_MEMORY"), "256")

    def test_total_memtable_size_explicit(self):
        self.assertEqual(_config().get("ZO_MEM_TABLE_MAX_SIZE"), "2048")

    def test_total_memtable_within_60_percent_of_limit(self):
        raw = _config().get("ZO_MEM_TABLE_MAX_SIZE")
        self.assertIsNotNone(raw, "ZO_MEM_TABLE_MAX_SIZE must be set")
        total = int(raw)
        limit = _mib(_resource("limits", "memory"))
        self.assertLessEqual(total, 0.6 * limit)

    def test_existing_keys_unchanged(self):
        cfg = _config()
        self.assertEqual(cfg.get("ZO_LOCAL_MODE"), "true")
        self.assertEqual(cfg.get("ZO_LOCAL_MODE_STORAGE"), "disk")
        self.assertEqual(cfg.get("ZO_COMPACT_DATA_RETENTION_DAYS"), "7")
        self.assertEqual(cfg.get("ZO_TELEMETRY"), "false")

    def test_docs_mention_memtable_setting(self):
        self.assertIn("ZO_MEM_TABLE_MAX_SIZE", _read(DOC))


if __name__ == "__main__":
    unittest.main()
