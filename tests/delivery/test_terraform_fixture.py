import os
import re
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TF_PATH = os.path.join(REPO_ROOT, "terraform", "delivery_targets.tf")
DESCRIPTOR_PATH = os.path.join(REPO_ROOT, "terraform", "delivery", "constant-learning-production.json")
FORBIDDEN_BLOCKS = ("resource", "data", "variable", "output", "module", "provider")


def _code(text):
    """Return the HCL text with block and line comments removed."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    kept = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#") or stripped.startswith("//"):
            continue
        kept.append(line)
    return "\n".join(kept)


class TerraformFixtureTests(unittest.TestCase):

    def _read_code(self):
        with open(TF_PATH) as fh:
            return _code(fh.read())

    def test_delivery_targets_tf_has_only_locals(self):
        code = self._read_code()
        top_level = re.findall(r'^([A-Za-z_][A-Za-z0-9_-]*)(?:\s+"[^"]*")*\s*\{', code, flags=re.M)
        self.assertEqual(top_level, ["locals"])
        for block in FORBIDDEN_BLOCKS:
            with self.subTest(block=block):
                self.assertIsNone(
                    re.search(r"(?m)^\s*%s\s+[^=\n]*\{" % block, code),
                    "found a %s block in delivery_targets.tf" % block)

    def test_tf_reads_descriptor_path(self):
        code = self._read_code()
        pattern = (r'delivery_target_constant_learning\s*=\s*jsondecode\(\s*file\(\s*'
                   r'"\$\{path\.module\}/delivery/constant-learning-production\.json"\s*\)\s*\)')
        self.assertRegex(code, pattern)
        self.assertTrue(os.path.isfile(DESCRIPTOR_PATH), DESCRIPTOR_PATH)


if __name__ == "__main__":
    unittest.main()
