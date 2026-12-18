import hashlib
import json
import os
import re
import subprocess
import unittest

import route_rehearsal

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
PROVIDER_PATH = os.path.join(REPO_ROOT, "terraform", "provider.tf")
MANIFEST_PATH = os.path.join(HERE, "protected_files.json")
FIXTURES = os.path.join(HERE, "fixtures")

VALID_BACKEND = """backend "azurerm" {
  resource_group_name  = "rg-helios-tfstate"
  storage_account_name = "stheliosinfrastate"
  container_name       = "tfstate"
  key                  = "infrastructure-helios.tfstate"
  use_azuread_auth     = true
}
"""


def _read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


TFVARS_EXAMPLE = "terraform/terraform.tfvars.example"
GRAFANA_TFVARS_BLOCK = re.compile(rb"\n# Grafana Cloud \(get these[^\n]*\n(?:# grafana_cloud_\w+[^\n]*(?:\n|$))+")


def _without_grafana_tfvars(base_bytes):
    """T9: the retired Grafana Cloud comment block (heading plus seven variable lines) removed."""
    return GRAFANA_TFVARS_BLOCK.sub(b"", base_bytes)


def _git(*args):
    """Run git in the repository root. Any failure fails the test; it never skips."""
    proc = subprocess.run(["git", "-C", REPO_ROOT] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise AssertionError("git %s failed (exit %d): %s" % (
            " ".join(args), proc.returncode, proc.stderr.decode("utf-8", "replace").strip()))
    return proc.stdout


class BackendIdentityTests(unittest.TestCase):

    def test_current_provider_tf_matches_backend(self):
        self.assertEqual(route_rehearsal.BACKEND, {
            "resource_group_name": "rg-helios-tfstate",
            "storage_account_name": "stheliosinfrastate",
            "container_name": "tfstate",
            "key": "infrastructure-helios.tfstate",
        })
        self.assertTrue(route_rehearsal.check_backend(_read_text(PROVIDER_PATH)))

    def test_changed_key_fails(self):
        changed = _read_text(os.path.join(FIXTURES, "provider_backend_changed.tf.txt"))
        self.assertIn('"infrastructure.tfstate"', changed)
        self.assertNotIn('"infrastructure-helios.tfstate"', changed)
        self.assertFalse(route_rehearsal.check_backend(changed))

    def test_check_backend_ignores_comments_and_whitespace(self):
        self.assertTrue(route_rehearsal.check_backend(VALID_BACKEND))
        variants = {
            "block comment holding a second backend": '/* backend "s3" {\n  key = "x"\n} */\n' + VALID_BACKEND,
            "hash comment inside the body": VALID_BACKEND.replace(
                "  use_azuread_auth", '  # key = "other"\n  use_azuread_auth'),
            "slash comment holding a second backend": '// backend "local" {}\n' + VALID_BACKEND,
            "compact whitespace": VALID_BACKEND.replace(
                'key                  = "infrastructure-helios.tfstate"', 'key="infrastructure-helios.tfstate"'),
        }
        for name, text in sorted(variants.items()):
            with self.subTest(variant=name):
                self.assertTrue(route_rehearsal.check_backend(text))

    def test_multiline_block_comment_inside_body_is_ignored(self):
        text = VALID_BACKEND.replace(
            "  use_azuread_auth",
            '  /* rotated key\n     key = "old.tfstate"\n     and more\n  */\n  use_azuread_auth')
        self.assertIn("/* rotated key", text)
        self.assertTrue(route_rehearsal.check_backend(text))

    def test_check_backend_rejects_missing_extra_or_second_backend(self):
        self.assertTrue(route_rehearsal.check_backend(VALID_BACKEND))
        variants = {
            "missing use_azuread_auth": VALID_BACKEND.replace("  use_azuread_auth     = true\n", ""),
            "use_azuread_auth false": VALID_BACKEND.replace(
                "use_azuread_auth     = true", "use_azuread_auth     = false"),
            "missing key": VALID_BACKEND.replace('  key                  = "infrastructure-helios.tfstate"\n', ""),
            "extra key": VALID_BACKEND.replace("}\n", '  access_key = "x"\n}\n'),
            "second backend block": VALID_BACKEND + 'backend "local" {\n  path = "terraform.tfstate"\n}\n',
            "other backend label": VALID_BACKEND.replace('backend "azurerm"', 'backend "s3"'),
        }
        for name, text in sorted(variants.items()):
            with self.subTest(variant=name):
                self.assertFalse(route_rehearsal.check_backend(text))

    def test_protected_files_unchanged(self):
        # Same approach as test_protected_files.py: recorded hash must match the base blob, and the
        # working-tree file must equal that blob.
        with open(MANIFEST_PATH) as fh:
            manifest = json.load(fh)
        listed = manifest["sha256"]
        self.assertIn("terraform/provider.tf", listed)
        base = manifest["base"]
        for path in sorted(listed):
            with self.subTest(path=path):
                base_bytes = _git("show", "%s:%s" % (base, path))
                self.assertEqual(hashlib.sha256(base_bytes).hexdigest(), listed[path],
                                 "recorded hash differs from the base blob")
                with open(os.path.join(REPO_ROOT, path), "rb") as fh:
                    current = fh.read()
                amended = manifest.get("amended", {}).get(path)
                if amended is None and path == TFVARS_EXAMPLE:
                    self.assertIn(current, (base_bytes, _without_grafana_tfvars(base_bytes)),
                                  "%s may only lose the retired Grafana Cloud block" % path)
                elif amended is None:
                    self.assertEqual(current, base_bytes, "%s changed since the base commit" % path)
                else:
                    self.assertEqual(hashlib.sha256(current).hexdigest(), amended["sha256"],
                                     "%s differs from its reviewed amendment (%s)" % (path, amended["card"]))


if __name__ == "__main__":
    unittest.main()
