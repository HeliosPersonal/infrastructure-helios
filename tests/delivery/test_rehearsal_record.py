import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
RECORD_PATH = os.path.join(HERE, "REHEARSAL.md")
REQUIRED_HEADINGS = [
    "Scope",
    "Rehearsed steps",
    "Risks",
    "Dedicated namespace prerequisite",
    "Independent review",
]
LEVEL2 = re.compile(r"^##\s+(.*?)\s*$")


def _record_text():
    if not os.path.exists(RECORD_PATH):
        raise AssertionError("REHEARSAL.md is missing: %s" % RECORD_PATH)
    with open(RECORD_PATH, encoding="utf-8") as fh:
        return fh.read()


def _level2_headings(text):
    return [m.group(1) for m in (LEVEL2.match(line) for line in text.splitlines()) if m]


def _section(text, title):
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if LEVEL2.match(line) and LEVEL2.match(line).group(1) == title:
            start = index + 1
            break
    if start is None:
        raise AssertionError("missing heading: ## %s" % title)
    body = []
    for line in lines[start:]:
        if LEVEL2.match(line):
            break
        body.append(line)
    return "\n".join(body)


class RehearsalRecordTests(unittest.TestCase):

    def test_record_has_required_headings(self):
        self.assertEqual(_level2_headings(_record_text()), REQUIRED_HEADINGS)

    def test_prerequisite_section_names_namespace_and_arch13(self):
        section = _section(_record_text(), "Dedicated namespace prerequisite")
        lowered = section.lower()
        self.assertIn("cannot be proven", lowered)
        self.assertIn("constant-learning-production", section)
        self.assertIn("ARCH-13", section)
        self.assertIn("prerequisite", lowered)
        self.assertIn("first live release", lowered)
        self.assertIn("no live move", lowered)

    def test_scope_section_states_synthetic_replay_and_arch11(self):
        section = _section(_record_text(), "Scope")
        lowered = section.lower()
        self.assertIn("synthetic", lowered)
        self.assertIn("fixture", lowered)
        self.assertIn("ARCH-11", section)
        self.assertIn("constant-learning-poc", section)

    def test_risks_list_cloudflare_origin_read(self):
        self.assertIn("cloudflare-origin", _section(_record_text(), "Risks"))


if __name__ == "__main__":
    unittest.main()
