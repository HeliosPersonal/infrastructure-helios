"""Offline checks for the review-only T12 Terraform rollout patch."""
import io
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

import olympus_render as render

ROOT = Path(__file__).resolve().parents[2]
PATCH = ROOT / "tests/delivery/live/rollout/two-phase.patch"
BASE = "a46a173"


class RolloutPatchTests(unittest.TestCase):
    def test_patch_applies_to_pinned_base_and_renders_both_stages(self):
        archive = subprocess.run(["git", "archive", BASE, "terraform"], cwd=ROOT,
                                 check=True, capture_output=True).stdout
        with tempfile.TemporaryDirectory() as tmp:
            checkout = Path(tmp)
            with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
                tar.extractall(checkout)
            subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=checkout, check=True)
            subprocess.run(["git", "apply", str(PATCH)], cwd=checkout, check=True)
            tf = (checkout / "terraform/olympus.tf").read_text()
            self.assertIn('variable "olympus_control_plane_enabled" {\n  description', tf)
            self.assertIn('default     = false\n}', tf.split('variable "olympus_control_plane_enabled" {', 1)[1].split('}', 1)[0] + '}')
            self.assertIn('default     = true', tf.split('variable "olympus_backup_suspended" {', 1)[1].split('}', 1)[0])
            self.assertIn('control_plane_replicas            = var.olympus_control_plane_enabled ? 1 : 0', tf)
            self.assertIn('backup_storage_class       = var.olympus_backup_storage_class != "" ? var.olympus_backup_storage_class : var.olympus_storage_class', tf)
            backup_var = tf.split('variable "olympus_backup_storage_class" {', 1)[1].split('}', 1)[0]
            self.assertIn('default     = ""', backup_var)
            variables = render.load_vars()
            variables['storage_class'] = 'legacy-storage'
            for selected in ('', 'independent-backup-storage'):
                variables['backup_storage_class'] = selected or variables['storage_class']
                backup = render.render_file(str(checkout / 'terraform/olympus/31-pvc-backup.json.tftpl'), variables)
                artifacts = render.render_file(str(checkout / 'terraform/olympus/30-pvc-artifacts.json.tftpl'), variables)
                delivery = render.render_file(str(checkout / 'terraform/olympus/32-pvc-delivery.json.tftpl'), variables)
                self.assertEqual(backup['spec']['storageClassName'], selected or 'legacy-storage')
                self.assertEqual(artifacts['spec']['storageClassName'], 'legacy-storage')
                self.assertEqual(delivery['spec']['storageClassName'], 'legacy-storage')
            variables['backup_storage_class'] = 'independent-backup-storage'
            for replicas in (0, 1):
                variables['control_plane_replicas'] = replicas
                variables['backup_suspended_json'] = 'true'
                objects = [render.render_file(str(p), variables) for p in
                           sorted((checkout / 'terraform/olympus').glob('*.json.tftpl'))]
                keyed = render.by_key(objects)
                self.assertEqual(keyed['Deployment/olympus/olympus-api']['spec']['replicas'], replicas)
                self.assertEqual(keyed['Deployment/olympus/olympus-orchestrator']['spec']['replicas'], replicas)
                self.assertIs(keyed['CronJob/olympus/olympus-backup']['spec']['suspend'], True)


if __name__ == '__main__':
    unittest.main()
