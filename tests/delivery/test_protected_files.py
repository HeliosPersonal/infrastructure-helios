import hashlib
import json
import os
import subprocess
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MANIFEST_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "protected_files.json")
APPEND_ONLY_EXCLUDED = "terraform/variables.tf"


def _git(*args):
    """Run git in the repository root. Any failure fails the test; it never skips."""
    proc = subprocess.run(["git", "-C", REPO_ROOT] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise AssertionError("git %s failed (exit %d): %s" % (
            " ".join(args), proc.returncode, proc.stderr.decode("utf-8", "replace").strip()))
    return proc.stdout


class ProtectedFilesTests(unittest.TestCase):

    def setUp(self):
        with open(MANIFEST_PATH) as fh:
            self.manifest = json.load(fh)
        self.base = self.manifest["base"]

    def test_protected_files_unchanged(self):
        listed = self.manifest["sha256"]
        at_base = set(_git("ls-tree", "-r", "--name-only", self.base, ".github/workflows", "terraform")
                      .decode("utf-8").split())
        self.assertEqual(set(listed), at_base - {APPEND_ONLY_EXCLUDED},
                         "sha256 must list every base file under .github/workflows and terraform except variables.tf")
        for path in sorted(listed):
            with self.subTest(path=path):
                base_bytes = _git("show", "%s:%s" % (self.base, path))
                self.assertEqual(hashlib.sha256(base_bytes).hexdigest(), listed[path],
                                 "recorded hash differs from the base blob")
                with open(os.path.join(REPO_ROOT, path), "rb") as fh:
                    current = fh.read()
                self.assertEqual(current, base_bytes, "%s changed since the base commit" % path)

    def test_append_only_files_keep_base_prefix(self):
        for path in self.manifest["append_only"]:
            with self.subTest(path=path):
                base_bytes = _git("show", "%s:%s" % (self.base, path))
                with open(os.path.join(REPO_ROOT, path), "rb") as fh:
                    current = fh.read()
                self.assertTrue(current.startswith(base_bytes),
                                "%s no longer starts with its base content" % path)


if __name__ == "__main__":
    unittest.main()
