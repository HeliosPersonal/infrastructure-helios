import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import olympus_render as render


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tests/delivery/live/render-t12-manifests.py"
API_IMAGE = "ghcr.io/heliospersonal/olympus-api@sha256:" + "a" * 64
BACKUP_IMAGE = "ghcr.io/heliospersonal/olympus-backup@sha256:" + "b" * 64


class T12ManifestTests(unittest.TestCase):
    def run_renderer(self, output, api_image=API_IMAGE, backup_image=BACKUP_IMAGE):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--api-image", api_image,
             "--backup-image", backup_image, "--output", str(output)],
            cwd=ROOT, capture_output=True, text=True, check=False)

    def test_prepared_manifests_preserve_workload_contracts(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "manifests"
            result = self.run_renderer(output)
            self.assertEqual(result.returncode, 0, result.stderr)
            bootstrap = json.loads((output / "backup-bootstrap.yaml").read_text())
            migrate = json.loads((output / "migrate-first.yaml").read_text())
            admin = json.loads((output / "admin-register.json").read_text())

        cron = render.by_key(render.render_all())["CronJob/olympus/olympus-backup"]
        expected = cron["spec"]["jobTemplate"]["spec"]
        self.assertEqual((bootstrap["kind"], bootstrap["metadata"]["name"],
                          bootstrap["metadata"]["namespace"]),
                         ("Job", "olympus-backup-bootstrap", "olympus"))
        self.assertEqual(bootstrap["spec"]["backoffLimit"], 0)
        pod = bootstrap["spec"]["template"]
        original = expected["template"]
        self.assertEqual(pod["metadata"]["labels"], original["metadata"]["labels"])
        container = pod["spec"]["containers"][0]
        self.assertEqual(container["image"], BACKUP_IMAGE)
        self.assertEqual(container["args"].count("--bootstrap"), 1)
        self.assertEqual(container["command"], original["spec"]["containers"][0]["command"])
        env = {entry["name"]: entry.get("valueFrom") for entry in container["env"]}
        self.assertEqual(env["OLYMPUS_BACKUP_AZURE_SAS_URL"],
                         {"secretKeyRef": {"name": "olympus-backup", "key": "azure-sas-url"}})
        self.assertEqual((migrate["kind"], migrate["metadata"]["name"]),
                         ("Job", "olympus-migrate-first"))
        pod_spec = migrate["spec"]["template"]["spec"]
        migration = pod_spec["containers"][0]
        self.assertEqual(migration["image"], API_IMAGE)
        self.assertEqual(migration["command"], ["/usr/local/bin/olympus-migrate", "up"])
        volume = next(v for v in pod_spec["volumes"]
                      if v.get("persistentVolumeClaim", {}).get("claimName") == "olympus-backup")
        self.assertIs(volume["persistentVolumeClaim"]["readOnly"], True)
        mount = next(m for m in migration["volumeMounts"] if m["name"] == volume["name"])
        self.assertIs(mount["readOnly"], True)
        self.assertEqual(mount["mountPath"], "/var/lib/olympus/backup")
        admin_container = admin["spec"]["containers"][0]
        self.assertEqual(admin_container["image"], API_IMAGE)
        self.assertEqual(admin_container["command"], ["/usr/local/bin/olympus-admin", "register-project",
                                                    "--slug", "constant-learning", "--name", "Constant Learning"])
        admin_env = {e["name"]: e.get("valueFrom") for e in admin_container["env"]}
        self.assertEqual(admin_env["OLYMPUS_DATABASE_URL"],
                         {"secretKeyRef": {"name": "olympus-secrets", "key": "database-url"}})

    def test_bootstrap_requires_azure_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "manifests"
            result = self.run_renderer(output)
            self.assertEqual(result.returncode, 0, result.stderr)
            job = json.loads((output / "backup-bootstrap.yaml").read_text())
            env = job["spec"]["template"]["spec"]["containers"][0]["env"]
            required = [e for e in env if e["name"] == "OLYMPUS_BACKUP_REQUIRE_AZURE"]
            self.assertEqual(required, [{"name": "OLYMPUS_BACKUP_REQUIRE_AZURE", "value": "1"}])

    def test_mutable_image_tags_are_rejected_before_writing(self):
        for api, backup in (("ghcr.io/heliospersonal/olympus-api:latest", BACKUP_IMAGE),
                            (API_IMAGE, "ghcr.io/heliospersonal/olympus-backup:latest")):
            with self.subTest(api=api, backup=backup), tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp) / "manifests"
                result = self.run_renderer(output, api, backup)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(output.exists() and any(output.iterdir()))


if __name__ == "__main__":
    unittest.main()
