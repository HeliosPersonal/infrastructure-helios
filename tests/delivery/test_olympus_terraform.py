import json
import re
import unittest

import olympus_support as s
import test_protected_files

KNOWN = {
    "base_domain", "oly_host", "hook_host", "api_image", "orchestrator_image", "telegram_image",
    "backup_image", "backup_suspended_json", "proxy_image", "realm", "cf_team_domain", "storage_class", "openobserve_url",
    "k8s_api_peers_json", "telegram_replicas", "control_plane_replicas", "agent_api_ip", "agent_proxy_ip", "agent_image",
    "github_app_installation_id", "github_repositories", "telegram_bot_username",
    "api_telegram_env_json", "orchestrator_openobserve_env_json", "trusted_proxy_cidrs"}


class OlympusTerraformTests(unittest.TestCase):

    def setUp(self):
        self.text = s.read("terraform", "olympus.tf")
        self.resources = s.tf_blocks(self.text, "resource")

    def test_olympus_tf_is_disabled_by_default(self):
        variables = s.tf_blocks(self.text, "variable")
        self.assertRegex(variables["olympus_enabled"], r"default\s+=\s+false")
        for header, body in self.resources.items():
            with self.subTest(resource=header):
                if header == "kubernetes_manifest olympus":
                    self.assertRegex(body, r"for_each\s+=\s+var\.olympus_enabled \? fileset\(.*\) : toset\(\[\]\)")
                else:
                    self.assertIn("count = var.olympus_enabled ? 1 : 0", body)
        settings = json.loads(s.read("terraform", "olympus.auto.tfvars.json"))
        # T12: the control plane runs and scheduled backups are on; the defaults stay safe.
        self.assertIs(settings["olympus_enabled"], True)
        self.assertIs(settings["olympus_backup_suspended"], False)
        self.assertIs(settings["olympus_control_plane_enabled"], True)
        self.assertRegex(variables["olympus_backup_suspended"], r"default\s+=\s+true")
        self.assertRegex(variables["olympus_control_plane_enabled"], r"default\s+=\s+false")
        self.assertRegex(s.read("terraform", "olympus.tf"),
                         r"control_plane_replicas\s+=\s+var\.olympus_control_plane_enabled \? 1 : 0")
        self.assertRegex(s.read("terraform", "olympus.tf"),
                         r"backup_suspended_json\s+=\s+jsonencode\(var\.olympus_backup_suspended\)")
        for name in ("api", "orchestrator", "telegram", "backup", "proxy"):
            self.assertIn("@sha256:[0-9a-f]{64}$", variables["olympus_%s_image" % name])

    def test_priority_classes_declared(self):
        for name in ("olympus_control_plane", "olympus_agent_job"):
            self.assertIn("kubernetes_priority_class_v1 %s" % name, self.resources)

    def test_no_existing_file_changed(self):
        result = unittest.TestResult()
        test_protected_files.ProtectedFilesTests("test_protected_files_unchanged").run(result)
        self.assertEqual(result.failures + result.errors, [])

    def test_no_helm_release_secret_data_or_output(self):
        self.assertNotIn("helm_release", self.text)
        for kind in ("output", "data"):
            self.assertEqual(s.tf_blocks(self.text, kind), {})
        secrets = [h for h in self.resources if h.startswith("kubernetes_secret")]
        self.assertEqual(secrets, ["kubernetes_secret_v1 cloudflare_origin_olympus"])
        for obj in s.render.render_all():
            self.assertNotIn(obj["kind"], ("Secret", "HelmRelease"))

    def test_templates_only_use_known_placeholders(self):
        used = set()
        for path in s.render.template_paths() + [
                s.os.path.join(s.FIXTURES, "olympus-%s.json.tftpl" % n) for n in ("admin-pod", "migrate-job")]:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertNotIn("%{", text)
            names = set(s.render.PLACEHOLDER.findall(text))
            self.assertEqual(text.count("${"), len(s.render.PLACEHOLDER.findall(text)), path)
            used |= names
        self.assertEqual(used - KNOWN, set())
        self.assertEqual(set(s.render.load_vars()), KNOWN)
        for name in KNOWN:
            self.assertRegex(self.text, r"(?m)^\s+%s\s+=" % name)


if __name__ == "__main__":
    unittest.main()
