import hashlib
import json
import os
import re
import subprocess
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MANIFEST_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "protected_files.json")
APPEND_ONLY_EXCLUDED = "terraform/variables.tf"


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
                amended = self.manifest.get("amended", {}).get(path)
                if amended is None and path == TFVARS_EXAMPLE:
                    self.assertIn(current, (base_bytes, _without_grafana_tfvars(base_bytes)),
                                  "%s may only lose the retired Grafana Cloud block" % path)
                elif amended is None:
                    self.assertEqual(current, base_bytes, "%s changed since the base commit" % path)
                else:
                    self.assertEqual(hashlib.sha256(current).hexdigest(), amended["sha256"],
                                     "%s differs from its reviewed amendment (%s)" % (path, amended["card"]))

    def test_amended_entries_are_declared(self):
        amended = self.manifest.get("amended", {})
        for path, entry in sorted(amended.items()):
            with self.subTest(path=path):
                self.assertIn(path, self.manifest["sha256"])
                self.assertRegex(entry.get("sha256", ""), r"^[0-9a-f]{64}$")
                self.assertTrue(entry.get("card"), "amendment needs a card")
                self.assertTrue(entry.get("reason"), "amendment needs a reason")

    def test_only_reviewed_paths_are_amended(self):
        reviewed = [".github/workflows/deploy.yml", "terraform/values/alloy-values.yaml",
                    "terraform/values/alloy-fanout.alloy.tftpl", "terraform/values/openobserve-values.yaml"] + sorted(
            "terraform/%s.tf" % name for name in (
                "cloudflared", "headlamp", "ingress", "keycloak", "monitoring", "namespaces",
                "ollama", "outputs", "postgres", "rabbitmq", "redis"))
        amended = set(self.manifest.get("amended", {}))
        amended.discard(TFVARS_EXAMPLE)  # optional: T9 may amend the example file instead of a stripped-blob check
        self.assertEqual(sorted(amended), sorted(reviewed),
                         "a new amended path must be added here in the same reviewed change")

    def test_append_only_files_keep_base_prefix(self):
        for path in self.manifest["append_only"]:
            with self.subTest(path=path):
                base_bytes = _git("show", "%s:%s" % (self.base, path))
                # T9 deletes the seven grafana_cloud_* variables; everything else stays a prefix
                stripped = re.sub(rb'variable\s+"grafana_cloud_\w+"\s*\{[^}]*\}\n\n?', b"", base_bytes)
                with open(os.path.join(REPO_ROOT, path), "rb") as fh:
                    current = fh.read()
                self.assertEqual(hashlib.sha256(current).hexdigest(),
                                 self.manifest["append_only_exception"][path]["sha256"])
                # the three delivery flags may flip their default (test_qualify_static guards this too)
                flag = re.compile(rb'(variable\s+"(?:openobserve_enabled|openobserve_qualify_enabled|'
                                  rb'openobserve_heartbeat_enabled)"\s*\{[^}]*?\bdefault\s*=\s*)(?:true|false)')
                base_bytes, stripped, current = (flag.sub(rb"\1FLAG", data) for data in (base_bytes, stripped, current))
                # Owner-approved Ollama CPU limit and its validation are the only
                # permitted change to this existing variable block.
                ollama = re.compile(rb'variable "ollama_cpu_limit" \{.*?\n\}', re.S)
                base_block = ollama.search(base_bytes).group(0)
                current = ollama.sub(lambda _: base_block, current, count=1)
                self.assertTrue(current.startswith(base_bytes) or current.startswith(stripped),
                                "%s no longer starts with its base content" % path)


if __name__ == "__main__":
    unittest.main()
