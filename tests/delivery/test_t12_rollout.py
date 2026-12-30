"""Offline checks for the two T12 rollout stages."""
import unittest

import olympus_render as render


class RolloutStageTests(unittest.TestCase):
    def test_both_stages_render_with_backup_suspended_and_azure_required(self):
        for replicas in (0, 1):
            with self.subTest(replicas=replicas):
                keyed = render.by_key(render.render_all(overrides={
                    "control_plane_replicas": replicas, "backup_suspended_json": "true"}))
                for name in ("olympus-api", "olympus-orchestrator"):
                    self.assertEqual(keyed["Deployment/olympus/%s" % name]["spec"]["replicas"], replicas)
                cronjob = keyed["CronJob/olympus/olympus-backup"]["spec"]
                self.assertIs(cronjob["suspend"], True)
                env = cronjob["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["env"]
                self.assertIn({"name": "OLYMPUS_BACKUP_REQUIRE_AZURE", "value": "1"}, env)


if __name__ == "__main__":
    unittest.main()
