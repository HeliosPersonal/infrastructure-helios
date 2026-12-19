"""LogQL selectors in the Alloy values must parse in Alloy, not only in Python.

Alloy parses a `stage.match` selector as LogQL. Inside its double-quoted line
filter only the escapes \\" and \\\\ (and \\n, \\t) are valid, so a regex like
`\\[info\\]` or `\\s` is rejected at reload time ("invalid char escape") while
`alloy validate` and the Python simulator still accept it. Use character
classes such as `[[]` and `[ ]` instead.
"""
import pathlib
import re
import unittest

VALUES = pathlib.Path(__file__).resolve().parents[2] / "terraform/values/alloy-values.yaml"
SELECTOR = re.compile(r"^\s*selector\s*=\s*`(.+)`\s*$", re.M)
VALID_ESCAPES = set('"\\nt')


class AlloySelectorSyntaxTests(unittest.TestCase):
    def test_selectors_use_only_valid_logql_escapes(self):
        selectors = SELECTOR.findall(VALUES.read_text())
        self.assertGreater(len(selectors), 5)
        for selector in selectors:
            with self.subTest(selector=selector[:80]):
                for match in re.finditer(r"\\(.)", selector):
                    self.assertIn(match.group(1), VALID_ESCAPES,
                                  "invalid LogQL escape %r in %s" % (match.group(0), selector))


if __name__ == "__main__":
    unittest.main()
