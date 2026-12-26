"""Static checks of the not-yet-activated release identity module (constant-learning-poc T6, AC-06)."""
import glob
import os
import re
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODULE_DIR = os.path.join(REPO_ROOT, "deploy", "olympus", "identity")


class ReleaseTerraformTests(unittest.TestCase):

    def test_module_has_no_cluster_role_provider_or_other_namespace(self):
        path = os.path.join(MODULE_DIR, "main.tf")
        self.assertTrue(os.path.isfile(path), "not implemented: deploy/olympus/identity/main.tf is missing")
        with open(path) as fh:
            text = re.sub(r"(?m)^\s*(#|//).*$", "", fh.read())

        self.assertEqual(sorted(os.path.basename(p) for p in glob.glob(os.path.join(MODULE_DIR, "*.tf"))),
                         ["main.tf"])
        self.assertNotIn("cluster_role", text)
        self.assertNotRegex(text, r'(?m)^\s*(provider|backend|variable|output|module|data)\s+"')
        self.assertEqual(sorted(re.findall(r'(?m)^resource\s+"(\w+)"\s+"(\w+)"', text)), sorted(
            (kind, name) for kind, name in (
                ("kubernetes_service_account_v1", "constant_learning_release"),
                ("kubernetes_secret_v1", "constant_learning_release_token"),
                ("kubernetes_role_v1", "constant_learning_release"),
                ("kubernetes_role_binding_v1", "constant_learning_release"))))

        namespaces = re.findall(r'\bnamespace\s*=\s*(\S+)', text)
        self.assertTrue(namespaces)
        self.assertEqual(set(namespaces), {'"apps-production"'})

        self.assertRegex(text, r'required_version\s*=\s*">= 1\.10"')
        self.assertRegex(text, r'source\s*=\s*"hashicorp/kubernetes"')
        self.assertRegex(text, r'\bversion\s*=\s*"~> 3\.6"')
        self.assertRegex(text, r'automount_service_account_token\s*=\s*false')
        self.assertIn('"kubernetes.io/service-account-token"', text)
        self.assertIn('"kubernetes.io/service-account.name"', text)
        self.assertRegex(text, r'dynamic\s+"rule"')
        self.assertIn('jsondecode(file("${path.module}/../../targets/constant-learning-release-role.json"))', text)
        self.assertIn('"helios-olympus-release"', text)

        for root_file in glob.glob(os.path.join(REPO_ROOT, "terraform", "**", "*.tf"), recursive=True):
            with open(root_file) as fh:
                self.assertNotIn("deploy/olympus", fh.read(), "%s activates the module" % root_file)


if __name__ == "__main__":
    unittest.main()
