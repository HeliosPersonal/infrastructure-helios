import json
import os
import re
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(TESTS_DIR))

# Must exist: the OpenObserve definition and the step 2 support files.
REQUIRED_FILES = [
    os.path.join(REPO_ROOT, "terraform", "openobserve.tf"),
    os.path.join(REPO_ROOT, "terraform", "values", "openobserve-values.yaml"),
    os.path.join(TESTS_DIR, "pins.json"),
    os.path.join(TESTS_DIR, "docker_gate.py"),
    os.path.join(TESTS_DIR, "helm_render.py"),
    os.path.join(TESTS_DIR, "fixtures", "openobserve-criteria.json"),
]

# Step 3 files: scanned when present.
OPTIONAL_FILES = [
    os.path.join(TESTS_DIR, "test_openobserve_restore.py"),
    os.path.join(TESTS_DIR, "fixtures", "openobserve_logs.json"),
]

FORBIDDEN = re.compile(r"grafana|loki", re.IGNORECASE)
PINS_PATH = os.path.abspath(os.path.join(TESTS_DIR, "pins.json"))


def _relative(path):
    return os.path.relpath(path, REPO_ROOT)


class OpenObserveScopeTests(unittest.TestCase):

    def test_no_grafana_or_loki_reference(self):
        for path in REQUIRED_FILES:
            with self.subTest(file=_relative(path)):
                self.assertTrue(os.path.isfile(path), "%s must exist" % _relative(path))
        scanned = REQUIRED_FILES + [p for p in OPTIONAL_FILES if os.path.isfile(p)]
        for path in scanned:
            with self.subTest(file=_relative(path)):
                if os.path.abspath(path) == PINS_PATH:
                    # pins.json also holds the Alloy pin (T6), which names grafana/alloy by design.
                    # Only the OpenObserve object is scanned here.
                    with open(path, encoding="utf-8") as fh:
                        lines = json.dumps(json.load(fh)["openobserve"], indent=2).splitlines(True)
                else:
                    with open(path, encoding="utf-8") as fh:
                        lines = fh.readlines()
                hits = [(n, line.rstrip("\n")) for n, line in enumerate(lines, 1) if FORBIDDEN.search(line)]
                self.assertEqual(hits, [], "grafana or loki must not be referenced in this file")

    def test_fixture_records_all_marked_fixture(self):
        with open(os.path.join(TESTS_DIR, "fixtures", "openobserve_logs.json"), encoding="utf-8") as fh:
            records = json.load(fh)
        self.assertEqual(len(records), 10)
        self.assertEqual([r.get("source") for r in records], ["fixture"] * 10)


if __name__ == "__main__":
    unittest.main()
