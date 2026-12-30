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
            self.assertNotIn('olympus_backup_storage_class', tf)
            variables = render.load_vars()
            variables['storage_class'] = 'local-path'
            for name in ('31-pvc-backup', '30-pvc-artifacts', '32-pvc-delivery'):
                pvc = render.render_file(str(checkout / f'terraform/olympus/{name}.json.tftpl'), variables)
                self.assertEqual(pvc['spec']['storageClassName'], 'local-path')
            for replicas in (0, 1):
                variables['control_plane_replicas'] = replicas
                variables['backup_suspended_json'] = 'true'
                objects = [render.render_file(str(p), variables) for p in
                           sorted((checkout / 'terraform/olympus').glob('*.json.tftpl'))]
                keyed = render.by_key(objects)
                self.assertEqual(keyed['Deployment/olympus/olympus-api']['spec']['replicas'], replicas)
                self.assertEqual(keyed['Deployment/olympus/olympus-orchestrator']['spec']['replicas'], replicas)
                self.assertIs(keyed['CronJob/olympus/olympus-backup']['spec']['suspend'], True)
                env = keyed['CronJob/olympus/olympus-backup']['spec']['jobTemplate']['spec']['template']['spec']['containers'][0]['env']
                self.assertIn({'name': 'OLYMPUS_BACKUP_REQUIRE_AZURE', 'value': '1'}, env)


if __name__ == '__main__':
    unittest.main()
